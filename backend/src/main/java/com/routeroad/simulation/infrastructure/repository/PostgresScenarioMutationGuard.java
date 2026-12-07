package com.routeroad.simulation.infrastructure.repository;

import com.routeroad.simulation.application.interfaces.ScenarioMutationGuard;
import com.routeroad.simulation.application.reader.ScenarioReader;
import jakarta.persistence.EntityManager;
import java.util.Optional;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

@Component
@Profile("!context-smoke")
public class PostgresScenarioMutationGuard implements ScenarioMutationGuard {
    // Ключ общий для всех поколений сценария. Его можно использовать для блокировки из Python.
    public static final long LOCK_KEY = 0x524f555445524f41L;
    private final EntityManager entities;
    private final ScenarioStateRepository scenarios;

    private static final class Held implements TransactionSynchronization {}

    public PostgresScenarioMutationGuard(
            EntityManager entities, ScenarioStateRepository scenarios) {
        this.entities = entities;
        this.scenarios = scenarios;
    }

    @Override
    public Optional<ScenarioReader.Scenario> lock() {
        if (!TransactionSynchronizationManager.isActualTransactionActive()
                || TransactionSynchronizationManager.isCurrentTransactionReadOnly()) {
            throw new IllegalStateException("Scenario mutation requires a write transaction");
        }
        if (TransactionSynchronizationManager.getSynchronizations().stream()
                .noneMatch(Held.class::isInstance)) {
            entities.createNativeQuery("select pg_advisory_xact_lock(:key)")
                    .setParameter("key", LOCK_KEY)
                    .getSingleResult();
            TransactionSynchronizationManager.registerSynchronization(new Held());
        }
        return scenarios.findCurrentForUpdate().stream()
                .findFirst()
                .map(
                        s ->
                                new ScenarioReader.Scenario(
                                        s.getScenarioId(),
                                        s.getServiceDate(),
                                        s.getModelAnchorAt(),
                                        s.getRealAnchorAt(),
                                        s.getSpeed(),
                                        s.getRevision(),
                                        s.getConfig()));
    }

    @Override
    public void requireHeld() {
        if (!TransactionSynchronizationManager.isActualTransactionActive()
                || TransactionSynchronizationManager.getSynchronizations().stream()
                        .noneMatch(Held.class::isInstance)) {
            throw new IllegalStateException("Scenario barrier must be held");
        }
    }
}
