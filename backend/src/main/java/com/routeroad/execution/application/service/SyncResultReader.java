package com.routeroad.execution.application.service;

import com.routeroad.execution.api.dto.*;
import com.routeroad.execution.domain.SyncConflictReason;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.service.BusinessCommandService.ImmediateOutcome;
import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;

/** Не возвращает старую карточку из квитанции, если после действия заявка уже стала чужой. */
@Service
@Profile("!context-smoke")
public class SyncResultReader {
    private final AppUserRepository users;
    private final ScenarioClockQuery clocks;
    private final MeetingService meetings;

    public SyncResultReader(
            AppUserRepository users, ScenarioClockQuery clocks, MeetingService meetings) {
        this.users = users;
        this.clocks = clocks;
        this.meetings = meetings;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public SyncResult read(
            UUID actorId,
            UUID generation,
            List<SyncAction> actions,
            Map<UUID, ImmediateOutcome> outcomes) {
        var user =
                users.findById(actorId)
                        .filter(u -> u.isEnabled())
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                401,
                                                "UNAUTHENTICATED",
                                                "Требуется вход в систему"));
        if (user.getRole() != AppUserRole.REPRESENTATIVE || user.getCourierId() == null) {
            throw new CommandException(403, "FORBIDDEN", "Действие доступно представителю");
        }
        var clock =
                clocks.get(null)
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                409, "SCENARIO_RESET", "Сценарий изменился"))
                        .clock();
        if (!clock.scenarioId().equals(generation)) {
            throw new CommandException(409, "SCENARIO_RESET", "Сценарий изменился");
        }
        var actor = new Actor(user.getId(), user.getName(), Actor.Role.REPRESENTATIVE);
        var orders = new HashMap<UUID, Optional<OrderView>>();
        var seen = new HashSet<UUID>();
        var items = new ArrayList<SyncItemResult>();
        for (var action : actions) {
            var outcome = outcomes.get(action.clientActionId());
            var order =
                    orders.computeIfAbsent(
                                    action.orderId(),
                                    id -> {
                                        try {
                                            return Optional.of(
                                                    meetings.statusOrder(id, actor, clock));
                                        } catch (CommandException forbidden) {
                                            if (Set.of("ORDER_UNAVAILABLE", "ASSIGNMENT_CHANGED")
                                                    .contains(forbidden.code())) {
                                                return Optional.empty();
                                            }
                                            throw forbidden;
                                        }
                                    })
                            .orElse(null);
            boolean repeated = !seen.add(action.clientActionId()) || outcome.duplicate();
            items.add(
                    new SyncItemResult(
                            action.clientActionId(),
                            outcome.error() != null
                                    ? SyncItemResult.Result.CONFLICT
                                    : repeated
                                            ? SyncItemResult.Result.DUPLICATE
                                            : SyncItemResult.Result.APPLIED,
                            order,
                            outcome.error() == null
                                    ? null
                                    : SyncConflictReason.valueOf(
                                            outcome.error().path("code").asString())));
        }
        return new SyncResult(List.copyOf(items), clock);
    }
}
