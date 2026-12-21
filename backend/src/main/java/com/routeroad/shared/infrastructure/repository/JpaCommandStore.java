package com.routeroad.shared.infrastructure.repository;

import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.domain.*;
import com.routeroad.shared.infrastructure.entity.ApiCommandEntity;
import jakarta.persistence.EntityManager;
import java.time.Instant;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("!context-smoke")
public class JpaCommandStore implements CommandStore {
    private final ApiCommandRepository repository;
    private final EntityManager entities;
    private final CommandDocuments documents;
    private final ScenarioMutationGuard guard;

    public JpaCommandStore(
            ApiCommandRepository repository,
            EntityManager entities,
            CommandDocuments documents,
            ScenarioMutationGuard guard) {
        this.repository = repository;
        this.entities = entities;
        this.documents = documents;
        this.guard = guard;
    }

    @Override
    public Optional<CommandRecord> find(UUID id) {
        return repository.findById(id).map(this::view);
    }

    @Override
    public Optional<CommandRecord> find(UUID actor, UUID key) {
        return repository.findByActorIdAndIdempotencyKey(actor, key).map(this::view);
    }

    @Override
    public Optional<CommandRecord> findPlanningRequest(UUID requestId) {
        var ids =
                entities.createNativeQuery(
                                """
                select id from api_command where type in ('INITIAL_PLANNING','MANUAL_REASSIGN','COURIER_DELAYED')
                    and request#>>'{resolved,calculation,request_id}'=:request
                """,
                                UUID.class)
                        .setParameter("request", requestId.toString())
                        .getResultList();
        if (ids.size() > 1) {
            throw new IllegalStateException("Ambiguous planning request");
        }
        return ids.isEmpty() ? Optional.empty() : find((UUID) ids.getFirst());
    }

    @Override
    public Optional<CommandRecord> next(Collection<String> types, Instant now) {
        guard.requireHeld();
        if (types.isEmpty()) {
            return Optional.empty();
        }
        var ids =
                entities.createNativeQuery(
                                """
                select id from api_command where type in (:types) and (
                    (status='PENDING' and (request#>>'{execution,next_attempt_at}' is null
                        or cast(request#>>'{execution,next_attempt_at}' as timestamptz)<=:now))
                    or (status='RUNNING' and (request#>>'{execution,lease_until}' is null
                        or cast(request#>>'{execution,lease_until}' as timestamptz)<=:now)))
                order by created_at,id limit 1 for update skip locked
                """,
                                UUID.class)
                        .setParameter("types", types)
                        .setParameter("now", now)
                        .getResultList();
        return ids.isEmpty() ? Optional.empty() : find((UUID) ids.getFirst());
    }

    @Override
    public boolean unfinished(UUID scenario, String type) {
        return entities.createQuery(
                                "select count(c) from ApiCommandEntity c where c.scenarioId=:scenario and c.type=:type and c.status in :statuses",
                                Long.class)
                        .setParameter("scenario", scenario)
                        .setParameter("type", type)
                        .setParameter(
                                "statuses",
                                List.of(ApiCommandStatus.PENDING, ApiCommandStatus.RUNNING))
                        .getSingleResult()
                > 0;
    }

    @Override
    public List<CommandRecord> unfinished(UUID scenario) {
        return entities
                .createQuery(
                        "select c from ApiCommandEntity c where c.scenarioId=:scenario and c.status in :statuses order by c.id",
                        ApiCommandEntity.class)
                .setParameter("scenario", scenario)
                .setParameter(
                        "statuses", List.of(ApiCommandStatus.PENDING, ApiCommandStatus.RUNNING))
                .getResultList()
                .stream()
                .map(this::view)
                .toList();
    }

    @Override
    public CommandRecord save(CommandRecord c) {
        guard.requireHeld();
        var existing = repository.findById(c.id());
        ApiCommandEntity row;
        if (existing.isPresent()) {
            row = existing.get();
            row.transition(
                    documents.object(c.request()),
                    c.status(),
                    c.result(),
                    c.error(),
                    c.updatedAt());
        } else {
            row =
                    repository.save(
                            new ApiCommandEntity(
                                    c.id(),
                                    c.scenarioId(),
                                    c.actorId(),
                                    c.idempotencyKey(),
                                    c.type(),
                                    c.requestHash(),
                                    documents.object(c.request()),
                                    c.status(),
                                    c.result(),
                                    c.error(),
                                    c.createdAt(),
                                    c.updatedAt()));
        }
        repository.flush();
        return view(row);
    }

    @Override
    public void archiveClocks(UUID scenario, com.routeroad.shared.api.dto.Clock clock) {
        guard.requireHeld();
        // В старых записях может отсутствовать execution. Фиксируем часы того же поколения,
        // сохраняя результат команды и её автора.
        entities.createNativeQuery(
                        """
                update api_command set request=jsonb_set(request,'{execution}',
                    (case when jsonb_typeof(request->'execution')='object' then request->'execution' else '{}'::jsonb end)
                        ||jsonb_build_object('response_clock',cast(:clock as jsonb)),true)
                where scenario_id=:scenario and status in ('SUCCEEDED','FAILED')
                    and request#>'{execution,response_clock}' is null
                """)
                .setParameter("scenario", scenario)
                .setParameter("clock", documents.tree(clock).toString())
                .executeUpdate();
    }

    private CommandRecord view(ApiCommandEntity c) {
        return new CommandRecord(
                c.getId(),
                c.getScenarioId(),
                c.getActorId(),
                c.getIdempotencyKey(),
                c.getType(),
                c.getRequestHash(),
                documents.object(c.getRequest()),
                c.getStatus(),
                c.getResult(),
                c.getError(),
                c.getCreatedAt(),
                c.getUpdatedAt());
    }
}
