package com.routeroad.orders.application.service;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.execution.application.reader.OrderAlerts;
import com.routeroad.orders.api.dto.OrderDetailView;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.application.exception.OrderNotFoundException;
import com.routeroad.orders.application.reader.OrderReader;
import com.routeroad.orders.domain.RepresentativeOrderActions;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.api.dto.Page;
import com.routeroad.shared.domain.AppUserRole;
import java.time.LocalDate;
import java.util.UUID;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Service
public class OrderQueryService {
    private final OrderReader reader;
    private final ScenarioClockQuery scenario;
    private final AccountService accounts;
    private final OrderAlerts alerts;

    public OrderQueryService(
            OrderReader reader,
            ScenarioClockQuery scenario,
            AccountService accounts,
            OrderAlerts alerts) {
        this.reader = reader;
        this.scenario = scenario;
        this.accounts = accounts;
        this.alerts = alerts;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Page<OrderView> get(
            LocalDate date,
            String search,
            ServiceOrderStatus status,
            UUID courierId,
            Boolean assigned,
            int page,
            int pageSize) {
        if (page < 1 || pageSize < 1 || pageSize > 100) {
            throw new IllegalArgumentException("Invalid pagination");
        }
        var context =
                scenario.get(date)
                        .orElseThrow(
                                com.routeroad.scenario.application.exception
                                                .ScenarioNotInitializedException
                                        ::new);
        String pattern = com.routeroad.shared.application.TextSearch.contains(search);
        var result =
                reader.find(
                        new OrderReader.Filter(
                                context.date(), pattern, status, courierId, assigned),
                        pageSize,
                        ((long) page - 1) * pageSize,
                        context.date().equals(context.scenarioDate()),
                        context.clock().now());
        return new Page<>(
                result.items(), Math.toIntExact(result.total()), page, pageSize, context.clock());
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public OrderDetailView detail(UUID id, LocalDate date, String sessionLogin) {
        var viewer = accounts.current(sessionLogin);
        var context =
                scenario.get(date)
                        .orElseThrow(
                                com.routeroad.scenario.application.exception
                                                .ScenarioNotInitializedException
                                        ::new);
        var currentDate = reader.currentDate(id).orElseThrow(OrderNotFoundException::new);
        // Право читать заявку определяется привязкой аккаунта к представителю и подтверждённым
        // назначением.
        boolean dispatcher = viewer.role() == AppUserRole.DISPATCHER;
        OrderView order;
        if (dispatcher) {
            order =
                    reader.findOne(
                                    id,
                                    context.date(),
                                    context.date().equals(context.scenarioDate()),
                                    context.clock().now())
                            .orElseThrow(OrderNotFoundException::new);
        } else {

            order =
                    reader.findOne(id, currentDate, false, context.clock().now())
                            .orElseThrow(OrderNotFoundException::new);
            if (viewer.courierId() == null
                    || order.assignment() == null
                    || !viewer.courierId().equals(order.assignment().courierId())
                    || !context.date().equals(currentDate)) {
                throw new AccessDeniedException("Access denied");
            }
            var restrictions = reader.actionContext(id, viewer.courierId(), currentDate);
            order =
                    order.withActions(
                            RepresentativeOrderActions.forOrder(
                                    order.status(),
                                    currentDate.equals(context.scenarioDate()),
                                    restrictions.orderRefused(),
                                    restrictions.dayRefused(),
                                    restrictions.awaitingDecision(),
                                    restrictions.blockedByPrevious()));
        }

        return new OrderDetailView(
                order,
                alerts.find(
                        id,
                        context.date(),
                        dispatcher ? null : viewer.courierId(),
                        dispatcher && context.date().equals(context.scenarioDate()),
                        context.clock().now()),
                context.clock());
    }
}
