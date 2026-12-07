package com.routeroad.execution.application.service;

import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.execution.infrastructure.entity.BusinessEventEntity;
import com.routeroad.execution.infrastructure.repository.BusinessEventRepository;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.CommandRequestHasher;
import com.routeroad.simulation.application.interfaces.ScenarioMutationGuard;
import jakarta.persistence.EntityManager;
import java.time.*;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;

/** Событие фиксируется с бизнес-изменением; времена модельные, порядок подтверждений задаёт отдельная sequence. */
@Service
@Profile("!context-smoke")
public class BusinessEventWriter {
    private final BusinessEventRepository events;
    private final EntityManager entities;
    private final ScenarioMutationGuard guard;
    private final CommandDocuments documents;
    private final CommandRequestHasher normalization;

    public BusinessEventWriter(
            BusinessEventRepository events,
            EntityManager entities,
            ScenarioMutationGuard guard,
            CommandDocuments documents,
            CommandRequestHasher normalization) {
        this.events = events;
        this.entities = entities;
        this.guard = guard;
        this.documents = documents;
        this.normalization = normalization;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public UUID append(
            BusinessEventType type,
            LocalDate date,
            UUID orderId,
            UUID courierId,
            Actor actor,
            Instant occurredAt,
            Clock clock,
            String reason,
            Map<String, Object> payload) {
        guard.requireHeld();
        var generation =
                guard.lock().orElseThrow(() -> new IllegalStateException("Scenario not prepared"));
        if (!generation.id().equals(clock.scenarioId())) {
            throw new IllegalStateException("Event clock belongs to another generation");
        }
        var data = new LinkedHashMap<String, Object>(payload);
        data.put("actor", documents.object(actor));
        @SuppressWarnings("unchecked")
        var normalized = (Map<String, Object>) normalization.normalize(data);
        Long ordinal =
                type == BusinessEventType.PLAN_ACTIVATED
                        ? ((Number)
                                        entities.createNativeQuery(
                                                        "select nextval('business_event_activation_seq')")
                                                .getSingleResult())
                                .longValue()
                        : null;
        UUID id = UUID.randomUUID();
        events.save(
                new BusinessEventEntity(
                        id,
                        type,
                        date,
                        orderId,
                        courierId,
                        actor.id(),
                        occurredAt,
                        clock.now(),
                        reason,
                        normalized,
                        ordinal));
        return id;
    }
}
