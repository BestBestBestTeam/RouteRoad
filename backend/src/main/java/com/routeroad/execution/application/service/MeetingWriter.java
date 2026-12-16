package com.routeroad.execution.application.service;

import com.routeroad.execution.api.dto.AlertView;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.execution.infrastructure.mapper.AlertViewAssembler;
import com.routeroad.execution.infrastructure.repository.AlertRepository;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.exception.CommandException;
import jakarta.persistence.EntityManager;
import java.sql.Timestamp;
import java.time.LocalDate;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.*;

@Component
@Profile("!context-smoke")
@Transactional(propagation = Propagation.MANDATORY)
public class MeetingWriter {
    private final JdbcTemplate db;
    private final EntityManager em;
    private final BusinessEventWriter events;
    private final AlertRepository alerts;
    private final AlertViewAssembler assembler;
    private final ScenarioMutationGuard guard;

    public MeetingWriter(
            JdbcTemplate db,
            EntityManager em,
            BusinessEventWriter events,
            AlertRepository alerts,
            AlertViewAssembler assembler,
            ScenarioMutationGuard guard) {
        this.db = db;
        this.em = em;
        this.events = events;
        this.alerts = alerts;
        this.assembler = assembler;
        this.guard = guard;
    }

    /** Отказ тоже меняет версию, даже когда статус сохраняется. Работаем со снимками DTO. */
    public void change(OrderView order, ServiceOrderStatus status) {
        guard.requireHeld();
        if (db.update(
                        "update service_order set status=?, version=version+1 where id=? and version=?",
                        status.name(),
                        order.id(),
                        order.version())
                != 1) {
            throw new CommandException(409, "VERSION_CONFLICT", "Заявка была изменена");
        }
    }

    public void stopDay(UUID courier) {
        guard.requireHeld();
        if (db.update("update courier set is_available=false where id=? and is_available", courier)
                != 1) {
            throw new CommandException(409, "REFUSAL_ALREADY_ACCEPTED", "Отказ на день уже принят");
        }
    }

    public boolean hasRefusal(UUID order, UUID courier, LocalDate date) {
        return db.queryForObject(
                """
            select exists(select 1 from alert a join alert_order i on i.alert_id=a.id
            where a.kind='REFUSAL' and a.status='OPEN' and i.status='PENDING'
            and i.order_id=? and a.courier_id=? and a.service_date=?)
            """,
                Boolean.class,
                order,
                courier,
                date);
    }

    public AlertView open(
            UUID source,
            LocalDate date,
            UUID courier,
            List<UUID> orders,
            String code,
            String reason,
            Actor actor,
            Clock clock) {
        guard.requireHeld();
        em.flush();
        UUID id = UUID.randomUUID();
        boolean delay = code.equals("COURIER_DELAYED");
        boolean group = code.equals("COURIER_REFUSED") || orders.size() > 1;
        db.update(
                """
            insert into alert(id,source_event_id,service_date,courier_id,kind,scope,severity,status,reason_code,reason_text,created_at,deadline_at)
            values(?,?,?,?,?,?,?,'OPEN',?,?,?,?)
            """,
                id,
                source,
                date,
                courier,
                delay ? "DELAY" : "REFUSAL",
                group ? "COURIER_DAY" : "ORDER",
                delay ? "WARNING" : "CRITICAL",
                code,
                reason,
                Timestamp.from(clock.now()),
                Timestamp.from(clock.now().plusSeconds(600)));
        for (var order : orders) {
            db.update(
                    "insert into alert_order(alert_id,order_id,status) values(?,?,'PENDING')",
                    id,
                    order);
        }
        events.append(
                BusinessEventType.ALERT_CREATED,
                date,
                group ? null : orders.getFirst(),
                courier,
                actor,
                clock.now(),
                clock,
                reason,
                Map.of("order_ids", orders, "alert_id", id, "source_event_id", source));
        return assembler
                .assemble(alerts.findViewsByIds(List.of(id), date), false, clock.now())
                .getFirst();
    }

    public void resolve(
            UUID alert,
            UUID order,
            LocalDate date,
            UUID courier,
            String reason,
            Actor actor,
            Clock clock) {
        guard.requireHeld();
        var now = Timestamp.from(clock.now());
        if (db.update(
                        """
            update alert_order set status='RESOLVED',resolved_at=?,resolved_by=?,resolution_reason=?
            where alert_id=? and order_id=? and status='PENDING'
            """,
                        now,
                        actor.id(),
                        reason,
                        alert,
                        order)
                != 1) {
            throw new CommandException(
                    409, "REASSIGNMENT_NOT_ALLOWED", "По заявке уже принято решение");
        }
        events.append(
                BusinessEventType.ALERT_ORDER_RESOLVED,
                date,
                order,
                courier,
                actor,
                clock.now(),
                clock,
                reason,
                Map.of("alert_id", alert));
        if (db.update(
                        """
            update alert set status='RESOLVED',resolved_at=?,resolved_by=?,resolution_reason=?
            where id=? and status='OPEN' and not exists(select 1 from alert_order where alert_id=? and status='PENDING')
            """,
                        now,
                        actor.id(),
                        reason,
                        alert,
                        alert)
                == 1) {
            events.append(
                    BusinessEventType.ALERT_RESOLVED,
                    date,
                    null,
                    courier,
                    actor,
                    clock.now(),
                    clock,
                    reason,
                    Map.of("alert_id", alert));
        }
    }
}
