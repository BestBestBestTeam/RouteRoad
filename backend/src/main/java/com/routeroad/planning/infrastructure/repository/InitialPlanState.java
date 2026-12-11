package com.routeroad.planning.infrastructure.repository;

import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.orders.infrastructure.entity.ServiceOrderEntity;
import com.routeroad.orders.infrastructure.repository.ServiceOrderRepository;
import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.shared.application.exception.CommandException;
import jakarta.persistence.EntityManager;
import java.time.LocalDate;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

/** Короткий снимок области первоначального расчёта. Все вызовы идут после сценарного барьера. */
@Component
@Profile("!context-smoke")
public class InitialPlanState {
    private final EntityManager entities;
    private final ServiceOrderRepository orders;
    private final ScenarioMutationGuard guard;

    public InitialPlanState(
            EntityManager entities, ServiceOrderRepository orders, ScenarioMutationGuard guard) {
        this.entities = entities;
        this.orders = orders;
        this.guard = guard;
    }

    public List<ServiceOrderEntity> initialOrders(LocalDate date) {
        guard.requireHeld();
        if (count("select count(*) from business_event where type='PLAN_ACTIVATED'") > 0
                || count("select count(*) from route where is_active") > 0) {
            throw new CommandException(
                    409, "PLAN_ALREADY_ACTIVE", "Первоначальный план уже активирован");
        }
        if (count("select count(*) from scenario_state where seed is not null") != 1
                || count("select count(*) from office") == 0
                || count("select count(*) from courier") == 0) {
            throw new CommandException(409, "CONFLICT", "Сначала загрузите рабочий день");
        }
        var selected = orders.findAllByServiceDateOrderByIdAsc(date);
        if (selected.isEmpty()
                || selected.stream().anyMatch(o -> o.getStatus() != ServiceOrderStatus.NEW)) {
            throw new CommandException(
                    409,
                    "CONFLICT",
                    "Первоначальное планирование требует новые заявки выбранного дня");
        }
        return selected;
    }

    private long count(String sql) {
        return ((Number) entities.createNativeQuery(sql).getSingleResult()).longValue();
    }
}
