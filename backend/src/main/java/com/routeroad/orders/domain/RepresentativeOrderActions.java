package com.routeroad.orders.domain;

import java.util.List;

/**
 * Projects actions for the current owner of an order. An unresolved alert item
 * suspends starting the meeting, while a meeting already in progress can still finish.
 */
public final class RepresentativeOrderActions {
    private RepresentativeOrderActions() {}

    public static List<String> forOrder(ServiceOrderStatus status, boolean currentDay,
                                         boolean orderRefused, boolean dayRefused, boolean awaitingDecision) {
        if (!currentDay || orderRefused) return List.of();
        if (dayRefused && status != ServiceOrderStatus.IN_PROGRESS) return List.of();
        return switch (status) {
            case ASSIGNED -> List.of("EN_ROUTE", "REPORT_DELAY", "REFUSE_ORDER");
            case EN_ROUTE -> List.of("ARRIVED", "REPORT_DELAY", "REFUSE_ORDER");
            case ARRIVED -> awaitingDecision ? List.of("REPORT_DELAY", "REFUSE_ORDER")
                    : List.of("IN_PROGRESS", "REPORT_DELAY", "REFUSE_ORDER");
            case IN_PROGRESS -> List.of("COMPLETED", "REPORT_DELAY");
            default -> List.of();
        };
    }
}
