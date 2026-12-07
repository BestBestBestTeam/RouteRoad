package com.routeroad.simulation.application.service;

import com.routeroad.simulation.application.interfaces.*;
import com.routeroad.simulation.config.DemoSettings;
import java.time.*;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;

@Service
@Profile("!context-smoke")
public class ScenarioBootstrapService {
    private final ScenarioMutationGuard guard;
    private final ScenarioWriter writer;
    private final DemoSettings settings;
    private final java.time.Clock realClock;

    public ScenarioBootstrapService(
            ScenarioMutationGuard guard,
            ScenarioWriter writer,
            DemoSettings settings,
            java.time.Clock realClock) {
        this.guard = guard;
        this.writer = writer;
        this.settings = settings;
        this.realClock = realClock;
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public UUID initialize(LocalDate date, Instant modelAt) {
        settings.requireEnabled();
        var existing = guard.lock();
        if (existing.isPresent()) {
            return existing.get().id();
        }
        if (writer.hasAnySubjectData()) {
            throw new IllegalStateException(
                    "Subject data exists without scenario_state; manual review required");
        }
        if (date == null
                || modelAt == null
                || !date.equals(modelAt.atZone(settings.zone()).toLocalDate())) {
            throw new IllegalArgumentException(
                    "Explicit matching scenario date and anchor required");
        }
        UUID id = UUID.randomUUID();
        writer.createEmpty(id, date, modelAt, realClock.instant(), 1);
        return id;
    }
}
