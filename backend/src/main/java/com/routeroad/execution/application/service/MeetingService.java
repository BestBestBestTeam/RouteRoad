package com.routeroad.execution.application.service;

import com.routeroad.couriers.application.service.CourierScheduleService;
import com.routeroad.execution.api.MeetingController.*;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.application.reader.OrderReader;
import com.routeroad.orders.domain.*;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.time.*;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

@Service
@Profile("!context-smoke")
public class MeetingService {
    private final AppUserRepository users;
    private final OrderReader orders;
    private final CourierScheduleService schedules;
    private final BusinessEventWriter events;
    private final ScenarioClockQuery scenario;
    private final MeetingWriter writer;

    public MeetingService(
            AppUserRepository users,
            OrderReader orders,
            CourierScheduleService schedules,
            BusinessEventWriter events,
            ScenarioClockQuery scenario,
            MeetingWriter writer) {
        this.users = users;
        this.orders = orders;
        this.schedules = schedules;
        this.events = events;
        this.scenario = scenario;
        this.writer = writer;
    }

    public LocalDate day() {
        return scenario.get(null).orElseThrow().scenarioDate();
    }

    public UUID courier(Actor actor) {
        return users.findById(actor.id())
                .map(u -> u.getCourierId())
                .orElseThrow(MeetingService::forbidden);
    }

    public void validateTime(Instant at, Clock clock) {
        // При паузе все последовательные действия могут иметь одинаковое время.
        if (!at.atZone(ZoneId.of("Asia/Novosibirsk")).toLocalDate().equals(day())
                || at.isAfter(clock.now().plusMillis(1))) {
            throw new CommandException(
                    409, "INVALID_OCCURRED_AT", "Время действия не соответствует модельному дню");
        }
    }

    public OrderView current(UUID id, UUID courier, Clock clock) {
        var date = day();
        var order =
                orders.findOne(id, date, false, clock.now())
                        .orElseThrow(
                                () -> new CommandException(404, "NOT_FOUND", "Заявка не найдена"));
        if (order.assignment() == null
                || !courier.equals(order.assignment().courierId())
                || !order.serviceDate().equals(date)) {
            throw forbidden();
        }
        var ctx = orders.actionContext(id, courier, date);
        return order.withActions(
                RepresentativeOrderActions.forOrder(
                        order.status(),
                        true,
                        ctx.orderRefused(),
                        ctx.dayRefused(),
                        ctx.awaitingDecision(),
                        ctx.blockedByPrevious()));
    }

    public OrderView check(UUID id, UUID courier, String version, String action, Clock clock) {
        var order = current(id, courier, clock);
        if (order.status() == ServiceOrderStatus.CANCELLED) {
            throw conflict(order, "ORDER_CANCELLED", "Встреча отменена");
        }
        if (order.availableActions().isEmpty()
                && Set.of(
                                ServiceOrderStatus.ASSIGNED,
                                ServiceOrderStatus.EN_ROUTE,
                                ServiceOrderStatus.ARRIVED)
                        .contains(order.status())) {
            throw conflict(order, "REFUSAL_ALREADY_ACCEPTED", "Отказ уже принят");
        }
        if (!order.version().toString().equals(version)) {
            throw conflict(order, "VERSION_CONFLICT", "Заявка изменилась. Обновите карточку");
        }
        if (!order.availableActions().contains(action)) {
            throw conflict(
                    order,
                    "INVALID_STATUS_TRANSITION",
                    "Действие недоступно. Проверьте статус и порядок встреч в маршруте");
        }
        return order;
    }

    public Object status(UUID id, Status body, Actor actor, Clock clock, UUID commandId) {
        var courier = courier(actor);
        validateTime(body.occurredAt(), clock);
        var order = check(id, courier, body.baseVersion(), body.status().name(), clock);
        writer.change(order, body.status());
        events.append(
                BusinessEventType.STATUS_CHANGED,
                day(),
                id,
                courier,
                actor,
                body.occurredAt(),
                clock,
                body.reason() == null || body.reason().isBlank()
                        ? "Действие представителя"
                        : body.reason(),
                Map.of(
                        "command_id",
                        commandId,
                        "changes",
                        List.of(
                                Map.of(
                                        "field",
                                        "status",
                                        "before",
                                        order.status().name(),
                                        "after",
                                        body.status().name()))));
        return Map.of("result", "APPLIED", "order", current(id, courier, clock), "clock", clock);
    }

    public Object refuse(UUID id, Refusal body, Actor actor, Clock clock, UUID commandId) {
        var courier = courier(actor);
        validateTime(body.occurredAt(), clock);
        var order = check(id, courier, body.baseVersion(), "REFUSE_ORDER", clock);
        var reason = reason(body.reason());
        writer.change(order, order.status());
        var event =
                events.append(
                        BusinessEventType.ORDER_REFUSED,
                        day(),
                        id,
                        courier,
                        actor,
                        body.occurredAt(),
                        clock,
                        reason,
                        Map.of("command_id", commandId));
        var alert =
                writer.open(
                        event, day(), courier, List.of(id), "ORDER_REFUSED", reason, actor, clock);
        return Map.of("order", current(id, courier, clock), "alert", alert, "clock", clock);
    }

    public Object refuseDay(UUID id, DayRefusal body, Actor actor, Clock clock, UUID commandId) {
        if (!courier(actor).equals(id)) {
            throw forbidden();
        }
        if (!day().equals(body.date())) {
            throw new CommandException(400, "INVALID_REQUEST", "Выберите текущий рабочий день");
        }
        validateTime(body.occurredAt(), clock);
        var reason = reason(body.reason());
        writer.stopDay(id);
        var affected = new ArrayList<UUID>();
        var uncovered = new ArrayList<UUID>();
        for (var item : orders.findSchedule(id, day(), false, clock.now())) {
            var o = item.order();
            if (Set.of(
                            ServiceOrderStatus.ASSIGNED,
                            ServiceOrderStatus.EN_ROUTE,
                            ServiceOrderStatus.ARRIVED)
                    .contains(o.status())) {
                writer.change(o, o.status());
                affected.add(o.id());
                if (!writer.hasRefusal(o.id(), id, day())) {
                    uncovered.add(o.id());
                }
            }
        }
        var event =
                events.append(
                        BusinessEventType.COURIER_REFUSED,
                        day(),
                        null,
                        id,
                        actor,
                        body.occurredAt(),
                        clock,
                        reason,
                        Map.of(
                                "order_ids",
                                affected,
                                "command_id",
                                commandId,
                                "changes",
                                List.of(
                                        Map.of(
                                                "field",
                                                "is_available",
                                                "before",
                                                true,
                                                "after",
                                                false))));
        var alert =
                uncovered.isEmpty()
                        ? null
                        : writer.open(
                                event,
                                day(),
                                id,
                                uncovered,
                                "COURIER_REFUSED",
                                reason,
                                actor,
                                clock);
        var login = users.findById(actor.id()).orElseThrow().getLogin();
        var result = new LinkedHashMap<String, Object>();
        result.put("affected_order_ids", affected);
        result.put("alert", alert);
        result.put("clock", clock);
        result.put("courier", schedules.get(id, day(), login).courier());
        return result;
    }

    private static String reason(String text) {
        if (text.strip().length() < 3) {
            throw new CommandException(400, "INVALID_REQUEST", "Укажите причину отказа");
        }
        return text.strip();
    }

    private static CommandException forbidden() {
        return new CommandException(403, "FORBIDDEN", "Доступ запрещён");
    }

    private static CommandException conflict(OrderView order, String code, String message) {
        return new CommandException(409, code, message, Map.of("order", order, "reason", code));
    }
}
