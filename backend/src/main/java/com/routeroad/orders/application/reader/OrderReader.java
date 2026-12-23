package com.routeroad.orders.application.reader;

import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.domain.ServiceOrderStatus;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

public interface OrderReader {
    record Filter(
            LocalDate date,
            String search,
            ServiceOrderStatus status,
            UUID courierId,
            Boolean assigned) {}

    record Result(List<OrderView> items, long total) {}

    Result find(Filter filter, int pageSize, long offset, boolean allowActions, Instant modelNow);

    List<OrderView> findDay(LocalDate date);

    Optional<LocalDate> currentDate(UUID id);

    Optional<OrderView> findOne(
            UUID id, LocalDate date, boolean allowDispatcherActions, Instant modelNow);

    record ScheduledOrder(OrderView order, ActionContext context) {}

    List<ScheduledOrder> findSchedule(
            UUID courierId, LocalDate date, boolean allowDispatcherActions, Instant modelNow);

    /** Ограничения для каждой заявки возвращаются при пакетном чтении расписания и при чтении карточки. */
    record ActionContext(
            boolean orderRefused,
            boolean dayRefused,
            boolean awaitingDecision,
            boolean blockedByPrevious) {}

    ActionContext actionContext(UUID orderId, UUID courierId, LocalDate date);
}
