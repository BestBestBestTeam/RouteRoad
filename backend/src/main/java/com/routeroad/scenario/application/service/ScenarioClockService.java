package com.routeroad.scenario.application.service;

import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.scenario.infrastructure.repository.ScenarioStateRepository;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

/** Меняет скорость с сохранением текущего модельного момента, включая паузу (speed=0). */
@Service
@Profile("!context-smoke")
public class ScenarioClockService {
    private final ScenarioMutationGuard guard;
    private final ScenarioClockQuery clock;
    private final ScenarioStateRepository states;
    private final AppUserRepository users;
    private final java.time.Clock realClock;

    public ScenarioClockService(
            ScenarioMutationGuard guard,
            ScenarioClockQuery clock,
            ScenarioStateRepository states,
            AppUserRepository users,
            java.time.Clock realClock) {
        this.guard = guard;
        this.clock = clock;
        this.states = states;
        this.users = users;
        this.realClock = realClock;
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Clock changeSpeed(UUID accountId, UUID scenarioId, double speed) {
        guard.lock();
        var user =
                users.findById(accountId)
                        .filter(u -> u.isEnabled())
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                401,
                                                "UNAUTHENTICATED",
                                                "Требуется вход в систему"));
        if (user.getRole() != AppUserRole.DISPATCHER) {
            throw new CommandException(403, "FORBIDDEN", "Управление часами доступно диспетчеру");
        }
        if (!Double.isFinite(speed) || speed < 0) {
            throw new CommandException(
                    400, "INVALID_REQUEST", "Скорость должна быть конечной и неотрицательной");
        }
        var at = realClock.instant();
        var current =
                clock.getAt(null, at)
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                409,
                                                "SCENARIO_NOT_INITIALIZED",
                                                "Сценарий ещё не подготовлен"));
        if (!current.clock().scenarioId().equals(scenarioId)) {
            throw new CommandException(409, "SCENARIO_RESET", "Сценарий изменился");
        }
        var state = states.findById(scenarioId).orElseThrow();
        if (Double.compare(state.getSpeed(), speed) != 0) {
            state.load(
                    state.getSeed(),
                    state.getConfig(),
                    state.getServiceDate(),
                    current.clock().now(),
                    at,
                    speed);
        }
        return new Clock(scenarioId, current.clock().now(), speed, state.getRevision());
    }
}
