package com.routeroad.workday.infrastructure.reader;

import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.execution.domain.AlertStatus;
import com.routeroad.execution.infrastructure.repository.AlertRepository;
import com.routeroad.offices.infrastructure.repository.OfficeRepository;
import com.routeroad.orders.infrastructure.repository.ServiceOrderRepository;
import com.routeroad.planning.infrastructure.repository.RouteRepository;
import com.routeroad.workday.application.reader.WorkdayReader;
import java.time.LocalDate;
import java.util.List;
import org.springframework.data.domain.Sort;
import org.springframework.stereotype.Component;

@Component
public class JpaWorkdayReader implements WorkdayReader {
    private final ServiceOrderRepository orders;
    private final CourierRepository couriers;
    private final AlertRepository alerts;
    private final RouteRepository routes;
    private final OfficeRepository offices;

    public JpaWorkdayReader(
            ServiceOrderRepository orders,
            CourierRepository couriers,
            AlertRepository alerts,
            RouteRepository routes,
            OfficeRepository offices) {
        this.orders = orders;
        this.couriers = couriers;
        this.alerts = alerts;
        this.routes = routes;
        this.offices = offices;
    }

    @Override
    public Counts count(LocalDate date) {
        var count = orders.findWorkdayOrderCounts(date);
        return new Counts(
                count.getOrdersTotal(),
                count.getOrdersAssigned(),
                count.getOrdersCompleted(),
                couriers.count(),
                alerts.countByServiceDateAndStatus(date, AlertStatus.OPEN),
                routes.existsConfirmedActiveByPlanDate(date));
    }

    @Override
    public List<Office> findOffices() {
        return offices.findAll(Sort.by("name", "id")).stream()
                .map(
                        office ->
                                new Office(
                                        office.getId(),
                                        office.getName(),
                                        office.getAddress(),
                                        office.getLat(),
                                        office.getLon()))
                .toList();
    }
}
