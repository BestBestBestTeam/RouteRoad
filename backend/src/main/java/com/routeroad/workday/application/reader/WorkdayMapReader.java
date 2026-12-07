package com.routeroad.workday.application.reader;

import com.routeroad.offices.api.OfficeView;
import com.routeroad.workday.api.dto.MapView.*;
import java.time.LocalDate;
import java.util.List;

public interface WorkdayMapReader {
    record Result(
            List<MapOrder> orders,
            List<MapCourier> couriers,
            List<OfficeView> offices,
            List<MapRoute> routes,
            List<MapAlert> alerts) {}

    Result read(LocalDate date);
}
