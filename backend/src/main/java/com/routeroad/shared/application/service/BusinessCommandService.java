package com.routeroad.shared.application.service;

import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.*;
import com.routeroad.shared.application.*;
import com.routeroad.shared.application.exception.*;
import com.routeroad.shared.application.interfaces.*;
import com.routeroad.shared.domain.*;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.time.Instant;
import java.util.*;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.*;
import org.springframework.transaction.support.TransactionTemplate;

/** Сохраняет команды и применяет результаты отдельной транзакцией. */
@Service
@Profile("!context-smoke")
public class BusinessCommandService {
    public record Lease(CommandRecord command, UUID token) {}

    private final CommandStore store;
    private final CommandRequestHasher hasher;
    private final CommandDocuments documents;
    private final ScenarioMutationGuard guard;
    private final ScenarioClockQuery scenario;
    private final AppUserRepository users;
    private final java.time.Clock realClock;
    private final TransactionTemplate tx;
    private final Map<String, CommandHandler> handlers;
    private final long leaseSeconds;

    public BusinessCommandService(
            CommandStore store,
            CommandRequestHasher hasher,
            CommandDocuments documents,
            ScenarioMutationGuard guard,
            ScenarioClockQuery scenario,
            AppUserRepository users,
            java.time.Clock realClock,
            PlatformTransactionManager transactions,
            List<CommandHandler> handlers,
            @Value("${routeroad.commands.lease-seconds:30}") long leaseSeconds) {
        this.store = store;
        this.hasher = hasher;
        this.documents = documents;
        this.guard = guard;
        this.scenario = scenario;
        this.users = users;
        this.realClock = realClock;
        this.leaseSeconds = leaseSeconds;
        if (leaseSeconds < 1) {
            throw new IllegalArgumentException("Positive lease required");
        }

        this.tx = new TransactionTemplate(transactions);
        tx.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        this.handlers =
                handlers.stream()
                        .collect(Collectors.toUnmodifiableMap(CommandHandler::type, h -> h));
    }

    public Set<String> types() {
        return handlers.keySet();
    }

    public OperationAccepted accept(UUID actorId, UUID key, LogicalCommand input) {
        Objects.requireNonNull(key);
        Objects.requireNonNull(input.scenarioId());

        return transaction(
                () -> {
                    guard.lock();
                    var actor = actor(actorId);
                    var logical = hasher.logical(input);
                    var hash = hasher.hash(logical);

                    // При повторе возвращаем сохранённую операцию, в том числе после сброса.
                    var existing = store.find(actorId, key);
                    if (existing.isPresent()) {
                        var c = existing.get();
                        checkReplay(c, hash, logical);
                        handler(c.type()).authorize(actor);
                        return new OperationAccepted(c.id(), savedClock(c));
                    }

                    var context = scenario.get(null).orElseThrow(() -> reset());
                    if (!context.clock().scenarioId().equals(input.scenarioId())) {
                        throw reset();
                    }
                    var handler = handler(input.type());
                    handler.authorize(actor);
                    var resolved = handler.resolve(input, context.clock(), actor);

                    var execution = new LinkedHashMap<String, Object>();
                    execution.put("accepted_clock", documents.object(context.clock()));
                    var request = new LinkedHashMap<String, Object>();
                    request.put("logical", logical);
                    request.put("resolved", resolved);
                    request.put("execution", execution);
                    var c =
                            new CommandRecord(
                                    UUID.randomUUID(),
                                    input.scenarioId(),
                                    actorId,
                                    key,
                                    input.type(),
                                    hash,
                                    request,
                                    ApiCommandStatus.PENDING,
                                    null,
                                    null,
                                    context.clock().now(),
                                    context.clock().now());
                    store.save(c);
                    return new OperationAccepted(c.id(), context.clock());
                });
    }

    private void checkReplay(CommandRecord c, String hash, Map<String, Object> logical) {
        if (!c.requestHash().equals(hash)
                || !documents
                        .tree(documents.section(c.request(), "logical"))
                        .equals(documents.tree(logical))) {
            throw new CommandException(
                    409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другой команды");
        }
    }

    @FunctionalInterface
    public interface ImmediateAction {
        Object apply(Actor actor, Clock clock, UUID commandId);
    }

    /** Отказ валидации — данные решения; исключение writer по-прежнему откатывает транзакцию. */
    public record ImmediateDecision(Object result, CommandException rejection) {
        public static ImmediateDecision applied(Object result) {
            return new ImmediateDecision(result, null);
        }

        public static ImmediateDecision rejected(CommandException error) {
            return new ImmediateDecision(null, error);
        }
    }

    public record ImmediateOutcome(
            tools.jackson.databind.JsonNode result,
            tools.jackson.databind.JsonNode error,
            boolean duplicate,
            Clock clock) {}

    @FunctionalInterface
    public interface DecidingAction {
        ImmediateDecision apply(Actor actor, Clock clock, UUID commandId);
    }

    /** Короткая команда и её квитанция фиксируются в одной транзакции, без передачи worker. */
    public tools.jackson.databind.JsonNode immediate(
            UUID actorId, UUID key, LogicalCommand input, ImmediateAction action) {
        var outcome =
                immediateDecision(
                        actorId,
                        key,
                        input,
                        (actor, clock, commandId) ->
                                ImmediateDecision.applied(action.apply(actor, clock, commandId)));
        return immediateResponse(outcome, input.type());
    }

    public tools.jackson.databind.JsonNode immediateResponse(
            ImmediateOutcome outcome, String type) {
        if (outcome.error() != null) {
            var error = outcome.error();
            throw new CommandException(
                    409,
                    error.path("code").asString(),
                    error.path("message").asString(),
                    documents.object(error.path("details")));
        }
        if (outcome.duplicate() && type.equals("ORDER_STATUS")) {
            var result = documents.object(outcome.result());
            result.put("result", "DUPLICATE");
            return documents.tree(result);
        }
        return outcome.result();
    }

    /** Общая квитанция онлайн-статуса и sync: FAILED также терминален и идемпотентен. */
    public ImmediateOutcome immediateDecision(
            UUID actorId, UUID key, LogicalCommand input, DecidingAction action) {
        var receivedAt = realClock.instant();
        return transaction(
                () -> {
                    guard.lock();
                    var actor = actor(actorId);
                    if (actor.role() != Actor.Role.REPRESENTATIVE) {
                        throw new CommandException(
                                403, "FORBIDDEN", "Действие доступно представителю");
                    }
                    var logical = hasher.logical(input);
                    var hash = hasher.hash(logical);
                    var saved = store.find(actorId, key);
                    if (saved.isPresent()) {
                        var c = saved.get();
                        checkReplay(c, hash, logical);
                        if (!c.terminal()) {
                            throw new CommandException(
                                    503,
                                    "TEMPORARY_UNAVAILABLE",
                                    "Предыдущее действие ещё выполняется");
                        }
                        return new ImmediateOutcome(c.result(), c.error(), true, savedClock(c));
                    }
                    var clock =
                            scenario.get(null).orElseThrow(BusinessCommandService::reset).clock();
                    if (!clock.scenarioId().equals(input.scenarioId())) {
                        throw reset();
                    }
                    var id = UUID.randomUUID();
                    var decision = action.apply(actor, clock, id);
                    var result =
                            decision.rejection() == null ? documents.tree(decision.result()) : null;
                    var error =
                            decision.rejection() == null
                                    ? null
                                    : documents.tree(
                                            Map.of(
                                                    "code",
                                                    decision.rejection().code(),
                                                    "message",
                                                    decision.rejection().getMessage(),
                                                    "details",
                                                    decision.rejection().details()));
                    store.save(
                            new CommandRecord(
                                    id,
                                    input.scenarioId(),
                                    actorId,
                                    key,
                                    input.type(),
                                    hash,
                                    Map.of(
                                            "logical",
                                            logical,
                                            "execution",
                                            Map.of(
                                                    "response_clock",
                                                    documents.object(clock),
                                                    "received_at",
                                                    receivedAt.toString(),
                                                    "recorded_at",
                                                    realClock.instant().toString())),
                                    error == null
                                            ? ApiCommandStatus.SUCCEEDED
                                            : ApiCommandStatus.FAILED,
                                    result,
                                    error,
                                    clock.now(),
                                    clock.now()));
                    return new ImmediateOutcome(result, error, false, clock);
                });
    }

    /** Пакет не имеет собственного ключа: проверяются ключи его отдельных логических действий. */
    public record BatchContext(Clock clock, Map<UUID, CommandRecord> known) {}

    public BatchContext checkRepresentativeBatch(
            UUID actorId,
            UUID generation,
            Map<UUID, LogicalCommand> actions,
            Set<UUID> dependencies) {
        return transaction(
                () -> {
                    guard.lock();
                    var actor = actor(actorId);
                    if (actor.role() != Actor.Role.REPRESENTATIVE) {
                        throw new CommandException(
                                403, "FORBIDDEN", "Действие доступно представителю");
                    }
                    var known = new LinkedHashMap<UUID, CommandRecord>();
                    actions.forEach(
                            (key, action) ->
                                    store.find(actorId, key)
                                            .ifPresent(
                                                    saved -> {
                                                        var logical = hasher.logical(action);
                                                        checkReplay(
                                                                saved,
                                                                hasher.hash(logical),
                                                                logical);
                                                        known.put(key, saved);
                                                    }));
                    dependencies.forEach(
                            key -> {
                                if (!known.containsKey(key)) {
                                    store.find(actorId, key)
                                            .ifPresent(saved -> known.put(key, saved));
                                }
                            });
                    var current =
                            scenario.get(null).orElseThrow(BusinessCommandService::reset).clock();
                    if (!current.scenarioId().equals(generation)) {
                        throw reset();
                    }
                    return new BatchContext(current, Map.copyOf(known));
                });
    }

    public Optional<Lease> claim(Collection<String> types) {
        return transaction(
                () -> {
                    guard.lock();
                    var current = scenario.get(null);
                    var next = store.next(types, realClock.instant());
                    if (next.isEmpty()) {
                        return Optional.empty();
                    }

                    var c = next.get();
                    if (current.isEmpty()
                            || !c.scenarioId().equals(current.get().clock().scenarioId())) {
                        finishFailure(c, "SCENARIO_RESET", "Сценарий изменился", savedClock(c));
                        return Optional.empty();
                    }
                    try {
                        handler(c.type()).authorize(actor(c.actorId()));
                    } catch (CommandException inactive) {
                        finishFailure(
                                c, inactive.code(), inactive.getMessage(), current.get().clock());
                        return Optional.empty();
                    }

                    var execution = documents.section(c.request(), "execution");
                    if (c.status() == ApiCommandStatus.RUNNING) {
                        execution.remove("token");
                        execution.remove("lease_until");
                        c =
                                store.save(
                                        c.change(
                                                documents.execution(c.request(), execution),
                                                ApiCommandStatus.PENDING,
                                                null,
                                                null,
                                                current.get().clock().now()));
                    }

                    UUID token = UUID.randomUUID();
                    execution.put("token", token.toString());
                    execution.put(
                            "lease_until",
                            realClock.instant().plusSeconds(leaseSeconds).toString());
                    execution.remove("next_attempt_at");
                    execution.put(
                            "attempt",
                            ((Number) execution.getOrDefault("attempt", 0)).intValue() + 1);
                    var claimed =
                            store.save(
                                    c.change(
                                            documents.execution(c.request(), execution),
                                            ApiCommandStatus.RUNNING,
                                            null,
                                            null,
                                            current.get().clock().now()));
                    return Optional.of(new Lease(claimed, token));
                });
    }

    public void execute(Lease lease) {
        boolean current =
                transaction(
                        () -> {
                            guard.lock();
                            var found = store.find(lease.command().id());
                            return found.isPresent() && owns(found.get(), lease);
                        });
        if (!current) {
            return;
        }

        // Сетевой вызов идёт вне транзакции. При записи результата снова проверяем владение.
        try {
            var computed = handler(lease.command().type()).compute(lease.command());
            apply(lease, computed);
        } catch (RetryableCommandException temporary) {
            retry(lease);
        } catch (Exception failure) {
            fail(
                    lease,
                    failure instanceof CommandException safe
                            ? safe
                            : new CommandException(
                                    500, "INTERNAL_ERROR", "Не удалось выполнить операцию"));
        }
    }

    public boolean apply(Lease lease, Object computed) {
        return transaction(
                () -> {
                    guard.lock();
                    var context = scenario.get(null);
                    var found = store.find(lease.command().id());
                    if (found.isEmpty() || !owns(found.get(), lease)) {
                        return false;
                    }

                    var c = found.get();
                    if (context.isEmpty()
                            || !c.scenarioId().equals(context.get().clock().scenarioId())) {
                        finishFailure(c, "SCENARIO_RESET", "Сценарий изменился", savedClock(c));
                        return false;
                    }
                    var actor = actor(c.actorId());
                    handler(c.type()).authorize(actor);
                    var completion =
                            handler(c.type()).apply(c, computed, actor, context.get().clock());

                    var execution = documents.section(c.request(), "execution");
                    execution.put("completed_token", lease.token().toString());
                    execution.remove("token");
                    execution.remove("lease_until");
                    execution.put("response_clock", documents.object(completion.clock()));
                    store.save(
                            c.change(
                                    documents.execution(c.request(), execution),
                                    ApiCommandStatus.SUCCEEDED,
                                    completion.result(),
                                    null,
                                    completion.clock().now()));
                    return true;
                });
    }

    public boolean heartbeat(Lease lease) {
        return transaction(
                () -> {
                    guard.lock();
                    var context = scenario.get(null);
                    var found = store.find(lease.command().id());
                    if (context.isEmpty()
                            || found.isEmpty()
                            || !owns(found.get(), lease)
                            || !found.get()
                                    .scenarioId()
                                    .equals(context.get().clock().scenarioId())) {
                        return false;
                    }
                    var c = found.get();
                    var execution = documents.section(c.request(), "execution");
                    execution.put(
                            "lease_until",
                            realClock.instant().plusSeconds(leaseSeconds).toString());
                    store.save(
                            c.change(
                                    documents.execution(c.request(), execution),
                                    ApiCommandStatus.RUNNING,
                                    null,
                                    null,
                                    context.get().clock().now()));
                    return true;
                });
    }

    public void fail(Lease lease, CommandException error) {
        transaction(
                () -> {
                    guard.lock();
                    var current = scenario.get(null);
                    var found = store.find(lease.command().id());
                    if (found.isPresent() && owns(found.get(), lease)) {
                        var c = found.get();
                        var clock =
                                current.filter(s -> s.clock().scenarioId().equals(c.scenarioId()))
                                        .map(ScenarioClockQuery.Context::clock)
                                        .orElseGet(() -> savedClock(c));
                        Optional<Map<String, Object>> replacement;
                        try {
                            replacement = handler(c.type()).refreshAfterConflict(c, error, clock);
                        } catch (CommandException noLongerApplicable) {
                            finishFailure(
                                    c,
                                    noLongerApplicable.code(),
                                    noLongerApplicable.getMessage(),
                                    clock);
                            return null;
                        }
                        if (replacement.isPresent()) {
                            var request = documents.object(c.request());
                            request.put("resolved", replacement.get());
                            var execution = documents.section(request, "execution");
                            execution.remove("token");
                            execution.remove("lease_until");
                            execution.put("attempt", 0);
                            execution.put(
                                    "next_attempt_at",
                                    realClock.instant().plusSeconds(1).toString());
                            store.save(
                                    c.change(
                                            documents.execution(request, execution),
                                            ApiCommandStatus.PENDING,
                                            null,
                                            null,
                                            clock.now()));
                        } else {
                            finishFailure(c, error.code(), error.getMessage(), clock);
                        }
                    }
                    return null;
                });
    }

    private void retry(Lease lease) {
        transaction(
                () -> {
                    guard.lock();
                    var current = scenario.get(null);
                    var found = store.find(lease.command().id());
                    if (found.isPresent() && owns(found.get(), lease)) {
                        var c = found.get();
                        var execution = documents.section(c.request(), "execution");
                        var clock =
                                current.filter(s -> s.clock().scenarioId().equals(c.scenarioId()))
                                        .map(ScenarioClockQuery.Context::clock)
                                        .orElseGet(() -> savedClock(c));
                        if (((Number) execution.get("attempt")).intValue() >= 3) {
                            finishFailure(
                                    c,
                                    "TEMPORARY_UNAVAILABLE",
                                    "Операция временно недоступна",
                                    clock);
                        } else {
                            execution.remove("token");
                            execution.remove("lease_until");
                            execution.put(
                                    "next_attempt_at",
                                    realClock.instant().plusSeconds(1).toString());
                            store.save(
                                    c.change(
                                            documents.execution(c.request(), execution),
                                            ApiCommandStatus.PENDING,
                                            null,
                                            null,
                                            clock.now()));
                        }
                    }
                    return null;
                });
    }

    private void finishFailure(CommandRecord c, String code, String message, Clock clock) {
        var execution = documents.section(c.request(), "execution");
        execution.remove("token");
        execution.remove("lease_until");
        execution.put("response_clock", documents.object(clock));
        store.save(
                c.change(
                        documents.execution(c.request(), execution),
                        ApiCommandStatus.FAILED,
                        null,
                        documents.error(code, message),
                        clock.now()));
    }

    private boolean owns(CommandRecord c, Lease lease) {
        if (c.status() != ApiCommandStatus.RUNNING) {
            return false;
        }
        var execution = documents.section(c.request(), "execution");
        return lease.token().toString().equals(execution.get("token"))
                && execution.get("lease_until") instanceof String until
                && realClock.instant().isBefore(Instant.parse(until));
    }

    public Clock savedClock(CommandRecord c) {
        var execution = documents.section(c.request(), "execution");
        return documents.clock(
                execution.getOrDefault("response_clock", execution.get("accepted_clock")));
    }

    private Actor actor(UUID id) {
        if (id == null) {
            return new Actor(null, "Система", Actor.Role.SYSTEM);
        }
        var u =
                users.findById(id)
                        .filter(v -> v.isEnabled())
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                401,
                                                "UNAUTHENTICATED",
                                                "Требуется вход в систему"));
        return new Actor(
                u.getId(),
                u.getName(),
                u.getRole() == AppUserRole.DISPATCHER
                        ? Actor.Role.DISPATCHER
                        : Actor.Role.REPRESENTATIVE);
    }

    private CommandHandler handler(String type) {
        var handler = handlers.get(type);
        if (handler == null) {
            throw new CommandException(400, "INVALID_REQUEST", "Неизвестный тип команды");
        }
        return handler;
    }

    private static CommandException reset() {
        return new CommandException(409, "SCENARIO_RESET", "Сценарий отсутствует или изменился");
    }

    private <T> T transaction(Supplier<T> operation) {
        return tx.execute(s -> operation.get());
    }
}
