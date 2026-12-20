package com.routeroad.orders.infrastructure.repository;

import com.routeroad.orders.infrastructure.entity.ServiceOrderEntity;
import com.routeroad.orders.infrastructure.projection.OrderListRow;
import com.routeroad.orders.infrastructure.sql.OrderReadSql;
import java.time.LocalDate;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ServiceOrderRepository extends JpaRepository<ServiceOrderEntity, UUID> {

    @Query(
            value =
                    """
            select exists(select 1 from assignment a join business_event e
                on e.type='PLAN_ACTIVATED' and e.service_date=:date
                and e.payload->>'plan_version'=cast(a.plan_version as text)
                and e.payload->'order_ids' @> jsonb_build_array(cast(a.order_id as text))
                where a.order_id=:order and a.courier_id=:courier)
            """,
            nativeQuery = true)
    boolean wasConfirmedTo(
            @Param("order") UUID order,
            @Param("courier") UUID courier,
            @Param("date") LocalDate date);

    @Query(
            value =
                    """
            select max(occurred_at) from business_event
            where type='STATUS_CHANGED' and order_id=:order and courier_id=:courier and service_date=:date
                    and not coalesce(payload->'changes' @> '[{"field":"status","after":"CANCELLED"}]'::jsonb, false)
            """,
            nativeQuery = true)
    java.time.Instant lastStatusTime(
            @Param("order") UUID order,
            @Param("courier") UUID courier,
            @Param("date") LocalDate date);

    /** Квитанция подтверждает исполнителя и план при начале встречи. Обе смены
     * статуса должны образовывать непрерывную пару версий вплоть до текущей. */
    @Query(
            value =
                    """
            select case when count(*)=1 then min(c.created_at) end
            from business_event c
            join business_event b on b.order_id=c.order_id and b.service_date=c.service_date
                and b.type='STATUS_CHANGED' and b.actor_id=:actor and b.courier_id=:courier
                and b.created_at < c.created_at and b.occurred_at <= b.created_at
            join api_command a on cast(a.id as text)=b.payload->>'command_id'
                and a.scenario_id=:scenario and a.actor_id=:actor
                and a.type='ORDER_STATUS' and a.status='SUCCEEDED'
                and (cast(:previous as uuid) is null or a.idempotency_key=:previous)
            where c.type='STATUS_CHANGED' and c.order_id=:order and c.service_date=:date
                and (c.courier_id is null or c.courier_id=:courier)
                and c.payload->'changes' @> '[{"field":"status","before":"IN_PROGRESS","after":"CANCELLED"}]'::jsonb
                and b.payload->'changes' @> '[{"field":"status","before":"ARRIVED","after":"IN_PROGRESS"}]'::jsonb
                and b.payload->'changes' @> jsonb_build_array(jsonb_build_object(
                    'field','version','before',cast(:v - 2 as text),'after',cast(:v - 1 as text)))
                and c.payload->'changes' @> jsonb_build_array(jsonb_build_object(
                    'field','version','before',cast(:v - 1 as text),'after',cast(:v as text)))
                and a.request->'logical'->>'target'=cast(:order as text)
                and a.request->'logical'->'parameters'->>'status'='IN_PROGRESS'
                and a.result->'order'->>'id'=cast(:order as text)
                and a.result->'order'->>'status'='IN_PROGRESS'
                and a.result->'order'->>'version'=cast(:v - 1 as text)
                and a.result->'order'->'assignment'->>'courier_id'=cast(:courier as text)
                and a.result->'order'->'assignment'->>'plan_version'=cast(:plan as text)
                and exists (select 1 from business_event p where p.type='PLAN_ACTIVATED'
                    and p.service_date=:date and p.created_at<=b.occurred_at
                    and p.payload->>'plan_version'=cast(:plan as text)
                    and p.payload->'order_ids' @> jsonb_build_array(cast(:order as text)))
            """,
            nativeQuery = true)
    java.time.Instant confirmedCancellationTime(
            @Param("order") UUID order,
            @Param("date") LocalDate date,
            @Param("actor") UUID actor,
            @Param("courier") UUID courier,
            @Param("scenario") UUID scenario,
            @Param("plan") long plan,
            @Param("v") long version,
            @Param("previous") UUID previous);

    @org.springframework.data.jpa.repository.Lock(
            jakarta.persistence.LockModeType.PESSIMISTIC_WRITE)
    java.util.List<ServiceOrderEntity> findAllByServiceDateOrderByIdAsc(LocalDate serviceDate);

    Optional<ServiceOrderEntity> findByNumber(String number);

    Page<ServiceOrderEntity> findByServiceDate(LocalDate serviceDate, Pageable pageable);

    interface WorkdayOrderCounts {
        long getOrdersTotal();

        long getOrdersAssigned();

        long getOrdersCompleted();
    }

    @Query(value = OrderReadSql.COUNTS, nativeQuery = true)
    WorkdayOrderCounts findWorkdayOrderCounts(@Param("date") LocalDate date);

    @Query(value = OrderReadSql.ROWS, nativeQuery = true)
    java.util.List<OrderListRow> findOrderList(
            @Param("date") LocalDate date,
            @Param("search") String search,
            @Param("status") String status,
            @Param("courierId") UUID courierId,
            @Param("assigned") Boolean assigned,
            @Param("limit") int limit,
            @Param("offset") long offset);

    @Query(value = OrderReadSql.TOTAL, nativeQuery = true)
    long countOrderList(
            @Param("date") LocalDate date,
            @Param("search") String search,
            @Param("status") String status,
            @Param("courierId") UUID courierId,
            @Param("assigned") Boolean assigned);

    @Query(value = OrderReadSql.DAY, nativeQuery = true)
    java.util.List<OrderListRow> findDay(@Param("date") LocalDate date);

    @Query("select o.serviceDate from ServiceOrderEntity o where o.id = :id")
    Optional<LocalDate> findCurrentServiceDate(@Param("id") UUID id);

    @Query(value = OrderReadSql.DETAIL, nativeQuery = true)
    Optional<OrderListRow> findOrderDetail(@Param("id") UUID id, @Param("date") LocalDate date);

    interface ScheduleOrderRow extends OrderListRow, ActionState {}

    @Query(value = OrderReadSql.SCHEDULE, nativeQuery = true)
    java.util.List<ScheduleOrderRow> findSchedule(
            @Param("courierId") UUID courierId, @Param("date") LocalDate date);

    interface ActionState {
        boolean getAwaitingDecision();

        boolean getOrderRefused();

        boolean getDayRefused();

        boolean getBlockedByPrevious();
    }

    @Query(value = OrderReadSql.ACTION_CONTEXT, nativeQuery = true)
    ActionState findActionContext(
            @Param("orderId") UUID orderId,
            @Param("courierId") UUID courierId,
            @Param("date") LocalDate date);
}
