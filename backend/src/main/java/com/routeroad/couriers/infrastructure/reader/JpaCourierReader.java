package com.routeroad.couriers.infrastructure.reader;

import com.routeroad.couriers.api.dto.CourierView;
import com.routeroad.couriers.application.reader.CourierReader;
import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.shared.api.dto.Position;
import java.util.List;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class JpaCourierReader implements CourierReader {

    private final CourierRepository couriers;
    private final boolean demoEnabled;

    public JpaCourierReader(
            CourierRepository couriers,
            @Value("${routeroad.demo.enabled:false}") boolean demoEnabled) {
        this.couriers = couriers;
        this.demoEnabled = demoEnabled;
    }

    @Override
    public Result find(Filter filter, int pageSize, long offset) {
        long total =
                couriers.countCourierList(
                        filter.date(),
                        filter.search(),
                        filter.available(),
                        filter.hasOpenAlerts(),
                        filter.hasWorkload());

        var rows =
                couriers.findCourierList(
                        filter.date(),
                        filter.search(),
                        filter.available(),
                        filter.hasOpenAlerts(),
                        filter.hasWorkload(),
                        pageSize,
                        offset);
        var views =
                rows.stream()
                        .map(
                                row ->
                                        new CourierView(
                                                row.getId(),
                                                row.getName(),
                                                row.getOfficeId(),
                                                row.getShiftStart(),
                                                row.getShiftEnd(),
                                                Position.fromNullable(
                                                        row.getPositionLat(),
                                                        row.getPositionLon(),
                                                        row.getPositionAt()),
                                                row.getAvailable(),
                                                Math.toIntExact(row.getTotalOrders()),
                                                Math.toIntExact(row.getCompletedOrders()),
                                                Math.toIntExact(row.getOpenAlertCount()),
                                                List.of(),
                                                demoEnabled ? row.getLogin() : null))
                        .toList();

        return new Result(views, total);
    }
}
