package com.routeroad.planning.application.service;

import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.planning.api.PlanningResult;
import com.routeroad.planning.application.interfaces.*;
import com.routeroad.planning.infrastructure.repository.*;
import com.routeroad.scenario.application.reader.ScenarioReader;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.scenario.infrastructure.repository.ScenarioStateRepository;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.interfaces.*;
import com.routeroad.shared.domain.*;
import java.time.*;
import java.time.temporal.ChronoUnit;
import java.util.*;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

/** resolve/apply — короткие транзакции общей очереди; compute — только сетевой вызов и чтение. */
@Component
@Profile("!context-smoke")
public class InitialPlanningOperation implements CommandHandler {
    public static final String TYPE = "INITIAL_PLANNING";
    private final ObjectProvider<InitialPlanningClient> clients;
    private final ScenarioReader scenarios;
    private final ScenarioStateRepository states;
    private final InitialPlanState data;
    private final InitialPlanValidator validator;
    private final StoredPlanReader saved;
    private final RouteRepository routes;
    private final CommandStore commands;
    private final CommandDocuments documents;
    private final BusinessEventWriter events;
    private final ScenarioClockQuery clocks;
    private final String windowMode;

    public InitialPlanningOperation(
            ObjectProvider<InitialPlanningClient> clients,
            ScenarioReader scenarios,
            ScenarioStateRepository states,
            InitialPlanState data,
            InitialPlanValidator validator,
            StoredPlanReader saved,
            RouteRepository routes,
            CommandStore commands,
            CommandDocuments documents,
            BusinessEventWriter events,
            ScenarioClockQuery clocks,
            @Value("${routeroad.planning.window-mode:soft}") String windowMode) {
        this.clients = clients;
        this.scenarios = scenarios;
        this.states = states;
        this.data = data;
        this.validator = validator;
        this.saved = saved;
        this.routes = routes;
        this.commands = commands;
        this.documents = documents;
        this.events = events;
        this.clocks = clocks;
        this.windowMode = windowMode;
        if (!"soft".equals(windowMode)) {
            throw new IllegalArgumentException("Invalid planning window mode");
        }
    }

    @Override
    public String type() {
        return TYPE;
    }

    @Override
    public void authorize(Actor actor) {
        if (actor.role() != Actor.Role.DISPATCHER) {
            throw new CommandException(403, "FORBIDDEN", "Построение доступно диспетчеру");
        }
    }

    @Override
    public Map<String, Object> resolve(LogicalCommand command, Clock clock, Actor actor) {
        var state = scenarios.findCurrent().orElseThrow();
        var date = LocalDate.parse(command.parameters().get("date").toString());
        var algorithm = command.parameters().get("algorithm").toString();
        if (!date.equals(state.serviceDate()) || !Set.of("greedy", "ortools").contains(algorithm)) {
            throw new CommandException(400, "INVALID_REQUEST", "Недопустимый день или алгоритм");
        }
        var orders = data.initialOrders(date);
        if (!commands.unfinished(clock.scenarioId()).isEmpty()) {
            throw new CommandException(409, "CONFLICT", "Другая операция сценария ещё выполняется");
        }
        if (clients.getIfAvailable() == null) {
            throw new CommandException(
                    503, "PLANNER_UNAVAILABLE", "Расчётчик маршрутов не подключён");
        }
        Object speed = state.config().get("speed_kmh");
        if (!(speed instanceof Number n)
                || !Double.isFinite(n.doubleValue())
                || n.doubleValue() <= 0
                || n.doubleValue() > 120) {
            throw new CommandException(
                    400, "VALIDATION_ERROR", "Не настроена скорость планирования");
        }
        var request =
                new AssignRequest(
                        UUID.randomUUID(),
                        clock.now().truncatedTo(ChronoUnit.MICROS),
                        algorithm,
                        new AssignRequest.Scope(date),
                        new AssignRequest.Config(n.doubleValue(), windowMode));
        var resolved = new LinkedHashMap<String, Object>();
        resolved.put("calculation", documents.object(request));
        resolved.put("order_versions", versions(orders));
        resolved.put("calculation_attempt", 1);
        return resolved;
    }

    private Map<String, Object> versions(
            List<com.routeroad.orders.infrastructure.entity.ServiceOrderEntity> orders) {
        var result = new LinkedHashMap<String, Object>();
        orders.forEach(o -> result.put(o.getId().toString(), o.getVersion().toString()));
        return result;
    }

    public AssignRequest request(CommandRecord command) {
        return documents.convert(
                documents.section(command.request(), "resolved").get("calculation"),
                AssignRequest.class);
    }

    @Override
    public Object compute(CommandRecord command) {
        var request = request(command);
        var existing = saved.find(request.requestId());
        if (existing.isPresent()) {
            return existing.get();
        }
        var client = clients.getIfAvailable();
        if (client == null) {
            throw new CommandException(
                    503, "PLANNER_UNAVAILABLE", "Расчётчик маршрутов не подключён");
        }
        var token =
                UUID.fromString(
                        documents.section(command.request(), "execution").get("token").toString());
        return client.assign(request, command.scenarioId(), token);
    }

    @Override
    public Completion apply(CommandRecord command, Object computed, Actor actor, Clock clock) {
        var request = request(command);
        var orders = data.initialOrders(request.scope().date());
        var resolved = documents.section(command.request(), "resolved");
        var checked =
                validator.validate(
                        request,
                        documents.convert(computed, AssignResponse.class),
                        documents.object(resolved.get("order_versions")),
                        orders);
        var decisions =
                checked.assignments().stream()
                        .collect(java.util.stream.Collectors.toMap(a -> a.getOrderId(), a -> a));
        orders.forEach(
                o -> o.applyInitialAssignment(decisions.get(o.getId()).getCourierId() != null));
        var state = states.findById(command.scenarioId()).orElseThrow();
        state.selectPlanningAlgorithm(request.algorithm());
        // flush не меняет исторические строки Python; @Version увеличивается ровно один раз.
        int activated = routes.activateInitialPlan(checked.run().getPlanVersion());
        if (activated != checked.routes().size()) {
            throw InitialPlanValidator.invalid();
        }
        var currentClock = clocks.get(null).orElseThrow().clock();
        var ids = orders.stream().map(o -> o.getId()).toList();
        events.append(
                BusinessEventType.PLAN_ACTIVATED,
                request.scope().date(),
                null,
                null,
                actor,
                currentClock.now(),
                currentClock,
                "Первоначальный план активирован",
                Map.of(
                        "plan_version",
                        checked.run().getPlanVersion(),
                        "order_ids",
                        ids,
                        "command_id",
                        command.id(),
                        "request_id",
                        request.requestId()));
        var affected = checked.routes().stream().map(r -> r.getCourierId()).sorted().toList();
        return new Completion(
                documents.tree(
                        new PlanningResult(
                                checked.run().getPlanVersion(),
                                affected,
                                checked.run().getMetrics())),
                currentClock);
    }

    /** Новый снимок — новый расчётный request_id; сетевой повтор того же снимка его не меняет. */
    @Override
    public Optional<Map<String, Object>> refreshAfterConflict(
            CommandRecord command, CommandException error, Clock clock) {
        if (!error.code().equals("VERSION_CONFLICT")) {
            return Optional.empty();
        }
        var resolved = documents.section(command.request(), "resolved");
        int attempt = ((Number) resolved.get("calculation_attempt")).intValue();
        if (attempt >= 3) {
            return Optional.empty();
        }
        var old = request(command);
        var orders = data.initialOrders(old.scope().date());
        var next =
                new AssignRequest(
                        UUID.randomUUID(),
                        clock.now().truncatedTo(ChronoUnit.MICROS),
                        old.algorithm(),
                        old.scope(),
                        old.config());
        resolved.put("calculation", documents.object(next));
        resolved.put("order_versions", versions(orders));
        resolved.put("calculation_attempt", attempt + 1);
        return Optional.of(resolved);
    }
}
