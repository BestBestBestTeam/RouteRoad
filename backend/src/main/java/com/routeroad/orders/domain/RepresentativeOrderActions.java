package com.routeroad.orders.domain;

import java.util.List;

/**
 * Определяет действия текущего исполнителя заявки. Пока элемент алерта не разрешён, встречу нельзя
 * начать. Уже начатую встречу можно завершить.
 */
public final class RepresentativeOrderActions {
    private RepresentativeOrderActions() {}

    public static List<String> forOrder(
            ServiceOrderStatus status,
            boolean currentDay,
            boolean orderRefused,
            boolean dayRefused,
            boolean awaitingDecision,
            boolean blockedByPrevious) {
        if (!currentDay || orderRefused) {
            return List.of();
        }
        if (dayRefused && status != ServiceOrderStatus.IN_PROGRESS) {
            return List.of();
        }
        List<String> actions =
                switch (status) {
                    case ASSIGNED -> List.of("EN_ROUTE", "REPORT_DELAY", "REFUSE_ORDER");
                    case EN_ROUTE -> List.of("ARRIVED", "REPORT_DELAY", "REFUSE_ORDER");
                    case ARRIVED ->
                            awaitingDecision
                                    ? List.of("REPORT_DELAY", "REFUSE_ORDER")
                                    : List.of("IN_PROGRESS", "REPORT_DELAY", "REFUSE_ORDER");
                    case IN_PROGRESS -> List.of("COMPLETED", "REPORT_DELAY");
                    default -> List.of();
                };
        return blockedByPrevious && status != ServiceOrderStatus.IN_PROGRESS
                ? actions.stream()
                        .filter(a -> a.equals("REPORT_DELAY") || a.equals("REFUSE_ORDER"))
                        .toList()
                : actions;
    }
}
