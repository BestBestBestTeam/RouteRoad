package com.routeroad.couriers.infrastructure.projection;

import java.time.Instant;
import java.util.UUID;

public interface CourierListRow {
    UUID getId();

    String getName();

    String getLogin();

    UUID getOfficeId();

    Instant getShiftStart();

    Instant getShiftEnd();

    Double getPositionLat();

    Double getPositionLon();

    Instant getPositionAt();

    boolean getAvailable();

    long getTotalOrders();

    long getCompletedOrders();

    long getOpenAlertCount();
}
