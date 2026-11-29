package com.routeroad.execution.infrastructure.projection;

import java.util.UUID;

public interface OpenAlertOrderRow {
    UUID getId();

    UUID getCourierId();

    UUID getOrderId();
}
