package com.routeroad.execution.application.service;

import com.routeroad.execution.api.MeetingController.Status;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.execution.domain.SyncConflictReason;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.application.service.BusinessCommandService.*;
import com.routeroad.shared.domain.LogicalCommand;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import tools.jackson.databind.JsonNode;

/** Один логический ORDER_STATUS и одна квитанция независимо от HTTP-пути доставки. */
@Service
@Profile("!context-smoke")
public class StatusCommandService {
    private final BusinessCommandService commands;
    private final CommandDocuments documents;
    private final MeetingService meetings;
    private final BusinessEventWriter events;

    public StatusCommandService(
            BusinessCommandService commands,
            CommandDocuments documents,
            MeetingService meetings,
            BusinessEventWriter events) {
        this.commands = commands;
        this.documents = documents;
        this.meetings = meetings;
        this.events = events;
    }

    public LogicalCommand logical(UUID scenario, UUID order, Status status) {
        return new LogicalCommand("ORDER_STATUS", scenario, order, documents.object(status));
    }

    public JsonNode online(UUID actor, UUID key, UUID scenario, UUID order, Status body) {
        return commands.immediateResponse(
                submit(actor, key, scenario, order, body, null), "ORDER_STATUS");
    }

    public ImmediateOutcome submit(
            UUID actorId,
            UUID key,
            UUID scenario,
            UUID order,
            Status body,
            SyncConflictReason invalidDependency) {
        return commands.immediateDecision(
                actorId,
                key,
                logical(scenario, order, body),
                (actor, clock, commandId) -> {
                    OrderView prepared;
                    try {
                        // Даже повреждённая цепочка не должна раскрыть постороннюю заявку.
                        var accessible = meetings.statusOrder(order, actor, clock);
                        if (invalidDependency != null) {
                            throw new CommandException(
                                    409,
                                    invalidDependency.name(),
                                    "Повреждена связь офлайн-действий",
                                    Map.of(
                                            "order",
                                            accessible,
                                            "reason",
                                            invalidDependency.name()));
                        }
                        prepared = meetings.prepareStatus(order, body, actor, clock);
                    } catch (CommandException conflict) {
                        if (conflict.status() != 409 || !isConflict(conflict.code())) {
                            throw conflict;
                        }
                        // Проверки завершены до UPDATE. Сохраняем отказ и его аудит в той же
                        // транзакции.
                        var payload = new LinkedHashMap<String, Object>();
                        payload.put("client_action_ids", List.of(key));
                        payload.put("command_ids", List.of(commandId));
                        payload.put("reason_code", conflict.code());
                        payload.put("requested_order_id", order);
                        payload.put("attempt", documents.object(body));
                        var linkedOrder =
                                Set.of("ORDER_UNAVAILABLE").contains(conflict.code())
                                        ? null
                                        : order;
                        // При некорректном времени событие описывает отказ сейчас; исходное время
                        // остаётся в attempt.
                        var occurred =
                                conflict.code().equals("INVALID_OCCURRED_AT")
                                        ? clock.now()
                                        : body.occurredAt();
                        events.append(
                                BusinessEventType.OFFLINE_ACTION_CONFLICT,
                                meetings.day(),
                                linkedOrder,
                                meetings.courier(actor),
                                actor,
                                occurred,
                                clock,
                                conflict.code(),
                                payload);
                        return ImmediateDecision.rejected(conflict);
                    }
                    // Сбой writer не перехватывается как конфликт: вся транзакция должна
                    // откатиться.
                    return ImmediateDecision.applied(
                            meetings.applyStatus(prepared, body, actor, clock, commandId));
                });
    }

    private static boolean isConflict(String code) {
        try {
            SyncConflictReason.valueOf(code);
            return true;
        } catch (IllegalArgumentException unknown) {
            return false;
        }
    }
}
