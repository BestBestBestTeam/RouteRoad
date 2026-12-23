package com.routeroad.couriers.application.service;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.couriers.api.dto.CourierView;
import com.routeroad.couriers.api.dto.ScheduleView;
import com.routeroad.couriers.application.exception.CourierNotFoundException;
import com.routeroad.couriers.application.reader.CourierScheduleReader;
import com.routeroad.orders.application.reader.OrderReader;
import com.routeroad.orders.domain.RepresentativeOrderActions;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.scenario.application.exception.ScenarioNotInitializedException;
import com.routeroad.scenario.application.service.ScenarioClockQuery;
import com.routeroad.shared.domain.AppUserRole;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Service
public class CourierScheduleService {
    private final CourierScheduleReader reader;
    private final OrderReader orders;
    private final ScenarioClockQuery scenario;
    private final AccountService accounts;

    public CourierScheduleService(
            CourierScheduleReader reader,
            OrderReader orders,
            ScenarioClockQuery scenario,
            AccountService accounts) {
        this.reader = reader;
        this.orders = orders;
        this.scenario = scenario;
        this.accounts = accounts;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ScheduleView get(UUID id, LocalDate date, String sessionLogin) {
        var viewer = accounts.current(sessionLogin);
        boolean representative = viewer.role() == AppUserRole.REPRESENTATIVE;
        if (representative && (viewer.courierId() == null || !viewer.courierId().equals(id))) {
            throw new AccessDeniedException("Access denied");
        }
        var courier = reader.findCourier(id).orElseThrow(CourierNotFoundException::new);
        var context = scenario.get(date).orElseThrow(ScenarioNotInitializedException::new);
        boolean currentDay = context.date().equals(context.scenarioDate());
        var scheduled =
                orders.findSchedule(
                        id, context.date(), !representative && currentDay, context.clock().now());
        var views =
                scheduled.stream()
                        .map(
                                item ->
                                        item.order()
                                                .withActions(
                                                        representative
                                                                ? RepresentativeOrderActions
                                                                        .forOrder(
                                                                                item.order()
                                                                                        .status(),
                                                                                currentDay,
                                                                                item.context()
                                                                                        .orderRefused(),
                                                                                item.context()
                                                                                        .dayRefused(),
                                                                                item.context()
                                                                                        .awaitingDecision(),
                                                                                item.context()
                                                                                        .blockedByPrevious())
                                                                : item.order().availableActions()))
                        .toList();
        var details = reader.details(courier, context.date(), views);
        var courierView =
                new CourierView(
                        courier.id(),
                        courier.name(),
                        courier.officeId(),
                        courier.shiftStart(),
                        courier.shiftEnd(),
                        courier.position(),
                        courier.available(),
                        views.size(),
                        (int)
                                views.stream()
                                        .filter(o -> o.dayStatus() == ServiceOrderStatus.COMPLETED)
                                        .count(),
                        details.openAlertCount(),
                        representative && currentDay && courier.available() && !details.dayRefused()
                                ? List.of("REFUSE_WORKDAY")
                                : List.of(),
                        null);
        return new ScheduleView(
                context.date(),
                courierView,
                details.route(),
                views,
                details.offices(),
                context.clock());
    }
}
