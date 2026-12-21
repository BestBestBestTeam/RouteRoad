package com.routeroad.execution.application.service;

import com.routeroad.execution.api.dto.*;
import com.routeroad.execution.domain.SyncConflictReason;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.application.service.BusinessCommandService.ImmediateOutcome;
import com.routeroad.shared.domain.LogicalCommand;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

/** Каждое действие имеет свою транзакцию и квитанцию; ошибка транспорта не отменяет подтверждённый префикс. */
@Service
@Profile("!context-smoke")
public class SyncService {
    private final BusinessCommandService commands;
    private final StatusCommandService statuses;
    private final SyncResultReader results;

    public SyncService(
            BusinessCommandService commands,
            StatusCommandService statuses,
            SyncResultReader results) {
        this.commands = commands;
        this.statuses = statuses;
        this.results = results;
    }

    public SyncResult synchronize(UUID actor, UUID scenario, SyncRequest request) {
        var plan = SyncActionPlan.of(request.actions());
        var logical = new LinkedHashMap<UUID, LogicalCommand>();
        plan.ordered()
                .forEach(
                        a ->
                                logical.put(
                                        a.clientActionId(),
                                        statuses.logical(scenario, a.orderId(), a.command())));
        var dependencies = new HashSet<UUID>();
        request.actions().stream()
                .map(SyncAction::previousActionId)
                .filter(Objects::nonNull)
                .forEach(dependencies::add);
        var context = commands.checkRepresentativeBatch(actor, scenario, logical, dependencies);
        // Неизвестная внешняя ссылка определяется под барьером, а не случайным моментом появления
        // другого запроса.
        var outcomes = new LinkedHashMap<UUID, ImmediateOutcome>();
        for (var action : plan.ordered()) {
            outcomes.put(
                    action.clientActionId(),
                    statuses.submit(
                            actor,
                            action.clientActionId(),
                            scenario,
                            action.orderId(),
                            action.command(),
                            plan.cycles().contains(action.clientActionId())
                                            || (action.previousActionId() != null
                                                    && !logical.containsKey(
                                                            action.previousActionId())
                                                    && !context.known()
                                                            .containsKey(action.previousActionId()))
                                    ? SyncConflictReason.OFFLINE_CHAIN_INVALID
                                    : null));
        }
        return results.read(actor, scenario, request.actions(), outcomes);
    }
}
