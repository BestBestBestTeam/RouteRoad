package com.routeroad.couriers.application.service;

import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.api.dto.Position;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.time.ZoneId;
import java.util.Map;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/** Принимает измерение под тем же барьером, что reset и команды встреч. */
@Service
@Profile("!context-smoke")
@Transactional(propagation = Propagation.MANDATORY)
public class CourierPositionService {
    private final AppUserRepository users;
    private final CourierRepository couriers;
    private final ScenarioMutationGuard guard;
    private final ScenarioClockQuery clocks;

    public CourierPositionService(
            AppUserRepository users,
            CourierRepository couriers,
            ScenarioMutationGuard guard,
            ScenarioClockQuery clocks) {
        this.users = users;
        this.couriers = couriers;
        this.guard = guard;
        this.clocks = clocks;
    }

    public Object update(UUID courierId, Position position, Actor actor, Clock clock) {
        guard.requireHeld();
        var user = users.findById(actor.id()).orElseThrow();
        if (!courierId.equals(user.getCourierId())) {
            throw new CommandException(403, "FORBIDDEN", "Доступ запрещён");
        }
        if (position.at() == null
                || !Double.isFinite(position.lat())
                || !Double.isFinite(position.lon())
                || Math.abs(position.lat()) > 90
                || Math.abs(position.lon()) > 180) {
            throw new CommandException(400, "INVALID_REQUEST", "Некорректная позиция");
        }
        var day = clocks.get(null).orElseThrow().scenarioDate();
        if (!position.at().atZone(ZoneId.of("Asia/Novosibirsk")).toLocalDate().equals(day)
                || position.at().isAfter(clock.now().plusMillis(1))) {
            throw new CommandException(
                    409, "INVALID_OCCURRED_AT", "Недопустимое модельное время измерения");
        }
        var courier =
                couriers.findById(courierId)
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                404, "NOT_FOUND", "Представитель не найден"));
        // Повторные и запоздавшие измерения подтверждаются без отката актуальной позиции.
        if (courier.getPositionAt() == null || position.at().isAfter(courier.getPositionAt())) {
            courier.updatePosition(position);
        }
        return Map.of("clock", clock);
    }
}
