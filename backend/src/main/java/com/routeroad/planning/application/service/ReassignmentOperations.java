package com.routeroad.planning.application.service;

import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.execution.api.MeetingController.*;
import com.routeroad.execution.application.service.*;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.application.reader.OrderReader;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.planning.application.interfaces.*;
import com.routeroad.planning.application.interfaces.ReassignmentClient.*;
import com.routeroad.planning.domain.PlanningEventType;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.interfaces.*;
import com.routeroad.shared.domain.*;
import java.time.temporal.ChronoUnit;
import java.util.*;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.*;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration(proxyBeanMethods = false)
@Profile("!context-smoke")
public class ReassignmentOperations {
    private final MeetingService meetings;
    private final MeetingWriter writer;
    private final BusinessEventWriter events;
    private final OrderReader orders;
    private final CourierRepository couriers;
    private final ScenarioClockQuery scenario;
    private final JdbcTemplate db;
    private final CommandDocuments docs;
    private final ObjectProvider<ReassignmentClient> clients;
    private final boolean enabled;
    private final PartialPlanService plans;
    private final StoredPlanReader stored;

    public ReassignmentOperations(
            MeetingService meetings,
            MeetingWriter writer,
            BusinessEventWriter events,
            OrderReader orders,
            CourierRepository couriers,
            ScenarioClockQuery scenario,
            JdbcTemplate db,
            CommandDocuments docs,
            ObjectProvider<ReassignmentClient> clients,
            @Value("${routeroad.reassignment.enabled:false}") boolean enabled,
            PartialPlanService plans,
            StoredPlanReader stored) {
        this.meetings = meetings;
        this.writer = writer;
        this.events = events;
        this.orders = orders;
        this.couriers = couriers;
        this.scenario = scenario;
        this.db = db;
        this.docs = docs;
        this.clients = clients;
        this.enabled = enabled;
        this.plans = plans;
        this.stored = stored;
    }

    @Bean
    CommandHandler manualTransfer() {
        return new Operation(PlanningEventType.MANUAL_REASSIGN);
    }

    @Bean
    CommandHandler reportDelay() {
        return new Operation(PlanningEventType.COURIER_DELAYED);
    }

    private OrderView manual(UUID id, Transfer input, Clock clock, boolean accepting) {
        var date = meetings.day();
        var order =
                orders.findOne(id, date, false, clock.now())
                        .orElseThrow(
                                () -> new CommandException(404, "NOT_FOUND", "Заявка не найдена"));
        if (!order.version().toString().equals(input.baseVersion())) {
            throw InitialPlanValidator.stale();
        }
        if (!Set.of(
                                ServiceOrderStatus.ASSIGNED,
                                ServiceOrderStatus.EN_ROUTE,
                                ServiceOrderStatus.ARRIVED)
                        .contains(order.dayStatus())
                || order.assignment() == null
                || order.assignment().courierId() == null) {
            throw denied();
        }
        // Дедлайн относится к приёму команды. Завершение расчёта может оказаться позже.
        if (!db.queryForObject(
                """
            select exists(select 1 from alert a join alert_order i on i.alert_id=a.id
                where a.id=? and i.order_id=? and a.status='OPEN' and i.status='PENDING'
                and a.service_date=? and (a.courier_id is null or a.courier_id=?) and (? or a.deadline_at>?))
            """,
                Boolean.class,
                input.alert(),
                id,
                date,
                order.assignment().courierId(),
                !accepting,
                java.sql.Timestamp.from(clock.now()))) {
            throw denied();
        }
        var target =
                couriers.findById(input.target())
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                404, "NOT_FOUND", "Представитель не найден"));
        var ctx = orders.actionContext(id, input.target(), date);
        if (!target.getAvailable()
                || !target.getShiftEnd().isAfter(clock.now())
                || input.target().equals(order.assignment().courierId())
                || ctx.orderRefused()
                || ctx.dayRefused()) {
            throw denied();
        }
        return order;
    }

    private static CommandException denied() {
        return new CommandException(
                409,
                "REASSIGNMENT_NOT_ALLOWED",
                "Передача заявки этому представителю сейчас недоступна");
    }

    private ReassignmentClient client() {
        var client = clients.getIfAvailable();
        if (!enabled || client == null) {
            throw new CommandException(
                    503, "PLANNER_UNAVAILABLE", "Перераспределение ещё не подключено");
        }
        return client;
    }

    private final class Operation implements CommandHandler {
        private final PlanningEventType kind;
        private final boolean delay;

        Operation(PlanningEventType kind) {
            this.kind = kind;
            this.delay = kind == PlanningEventType.COURIER_DELAYED;
        }

        public String type() {
            return kind.name();
        }

        public void authorize(Actor actor) {
            if (actor.role() != (delay ? Actor.Role.REPRESENTATIVE : Actor.Role.DISPATCHER)) {
                throw new CommandException(403, "FORBIDDEN", "Действие недоступно");
            }
        }

        public Map<String, Object> resolve(LogicalCommand command, Clock clock, Actor actor) {
            var id = command.target();
            Event event;
            if (delay) {
                var input = docs.convert(command.parameters(), Delay.class);
                var courier = meetings.courier(actor);
                meetings.validateTime(input.occurredAt(), clock);
                meetings.check(id, courier, input.baseVersion(), "REPORT_DELAY", clock);
                event = new Event(kind, courier, List.of(id), null, input.seconds());
            } else {
                client();
                var input = docs.convert(command.parameters(), Transfer.class);
                var order = manual(id, input, clock, true);
                event =
                        new Event(
                                kind,
                                order.assignment().courierId(),
                                List.of(id),
                                input.target(),
                                null);
            }
            if (db.queryForObject(
                    """
                select exists(select 1 from api_command where type=? and status in ('PENDING','RUNNING')
                and (request#>>'{logical,target}'=? or (? and request#>>'{resolved,courier_id}'=?)))
                """,
                    Boolean.class,
                    type(),
                    id.toString(),
                    delay,
                    event.courier().toString())) {
                throw new CommandException(409, "CONFLICT", "Предыдущая операция ещё выполняется");
            }
            var resolved = new LinkedHashMap<String, Object>();
            resolved.put("courier_id", event.courier().toString());
            if (enabled) {
                client();
                var algorithm =
                        scenario.get(null)
                                .orElseThrow()
                                .config()
                                .getOrDefault("algorithm", "greedy")
                                .toString();
                var request =
                        new Request(
                                UUID.randomUUID(),
                                clock.now().truncatedTo(ChronoUnit.MICROS),
                                algorithm,
                                event);
                resolved.put("calculation", docs.object(request));
                resolved.put("order_versions", plans.snapshot(event, meetings.day()));
            }
            return resolved;
        }

        public Object compute(CommandRecord command) {
            var resolved = docs.section(command.request(), "resolved");
            if (!resolved.containsKey("calculation")) {
                return null;
            }
            var request = docs.convert(resolved.get("calculation"), Request.class);
            var saved = stored.find(request.requestId());
            if (saved.isPresent()) {
                return saved.get();
            }
            var token =
                    UUID.fromString(
                            docs.section(command.request(), "execution").get("token").toString());
            return client().reassign(request, command.scenarioId(), token);
        }

        public Completion apply(CommandRecord command, Object computed, Actor actor, Clock clock) {
            var logical = docs.section(command.request(), "logical");
            var params = logical.get("parameters");
            var id = UUID.fromString(logical.get("target").toString());
            var resolved = docs.section(command.request(), "resolved");
            var courier = UUID.fromString(resolved.get("courier_id").toString());
            var date = meetings.day();
            var calculated = resolved.containsKey("calculation");
            var result = new LinkedHashMap<String, Object>();
            if (delay) {
                var input = docs.convert(params, Delay.class);
                if (!meetings.courier(actor).equals(courier)) {
                    throw denied();
                }
                var order = meetings.check(id, courier, input.baseVersion(), "REPORT_DELAY", clock);
                var late =
                        calculated
                                ? activate(command, computed, resolved, actor, clock, result)
                                : List.<UUID>of();
                writer.change(order, order.status());
                var reason = "Задержка на " + input.seconds() / 60 + " мин.";
                var event =
                        events.append(
                                BusinessEventType.COURIER_DELAYED,
                                date,
                                id,
                                courier,
                                actor,
                                input.occurredAt(),
                                clock,
                                reason,
                                Map.of(
                                        "delay_s",
                                        input.seconds(),
                                        "command_id",
                                        command.id(),
                                        "eta_recalculated",
                                        calculated));
                result.put("eta_recalculated", calculated);
                result.put(
                        "alert_id",
                        late.isEmpty()
                                ? null
                                : writer.open(
                                                event,
                                                date,
                                                courier,
                                                late,
                                                "COURIER_DELAYED",
                                                reason,
                                                actor,
                                                clock)
                                        .id());
            } else {
                var input = docs.convert(params, Transfer.class);
                var order = manual(id, input, clock, false);
                if (!order.assignment().courierId().equals(courier)) {
                    throw denied();
                }
                activate(command, computed, resolved, actor, clock, result);
                writer.change(order, ServiceOrderStatus.ASSIGNED);
                var reason =
                        input.reason() == null || input.reason().isBlank()
                                ? "Ручное назначение диспетчером"
                                : input.reason();
                events.append(
                        BusinessEventType.ASSIGNMENT_CHANGED,
                        date,
                        id,
                        input.target(),
                        actor,
                        clock.now(),
                        clock,
                        reason,
                        Map.of(
                                "command_id",
                                command.id(),
                                "alert_id",
                                input.alert(),
                                "changes",
                                List.of(
                                        Map.of(
                                                "field",
                                                "courier_id",
                                                "before",
                                                courier,
                                                "after",
                                                input.target()))));
                writer.resolve(input.alert(), id, date, courier, reason, actor, clock);
            }
            return new Completion(docs.tree(result), clock);
        }

        private List<UUID> activate(
                CommandRecord command,
                Object computed,
                Map<String, Object> resolved,
                Actor actor,
                Clock clock,
                Map<String, Object> result) {
            var request = docs.convert(resolved.get("calculation"), Request.class);
            return plans.activate(
                    request,
                    computed,
                    docs.section(resolved, "order_versions"),
                    meetings.day(),
                    command.id(),
                    actor,
                    clock,
                    result);
        }
    }
}
