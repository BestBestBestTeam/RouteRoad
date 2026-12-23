package com.routeroad.planning.application.service;

import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.orders.api.dto.OrderView;
import com.routeroad.orders.application.reader.OrderReader;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.planning.application.interfaces.AssignResponse;
import com.routeroad.planning.application.interfaces.ReassignmentClient.*;
import com.routeroad.planning.domain.*;
import com.routeroad.planning.infrastructure.entity.*;
import com.routeroad.planning.infrastructure.repository.*;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import java.time.*;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

/** Частичный расчёт меняет только указанные маршруты. Исторические строки расчётчика неизменяемы. */
@Service
@Profile("!context-smoke")
public class PartialPlanService {
    private final OrderReader orders;
    private final CourierRepository couriers;
    private final PlanningRunRepository runs;
    private final AssignmentRepository assignments;
    private final RouteRepository routes;
    private final RouteStopRepository stops;
    private final BusinessEventWriter events;

    public PartialPlanService(
            OrderReader orders,
            CourierRepository couriers,
            PlanningRunRepository runs,
            AssignmentRepository assignments,
            RouteRepository routes,
            RouteStopRepository stops,
            BusinessEventWriter events) {
        this.orders = orders;
        this.couriers = couriers;
        this.runs = runs;
        this.assignments = assignments;
        this.routes = routes;
        this.stops = stops;
        this.events = events;
    }

    private Set<UUID> affected(Event event) {
        return event.target() == null
                ? Set.of(event.courier())
                : Set.of(event.courier(), event.target());
    }

    private Map<UUID, OrderView> current(Event event, LocalDate date) {
        var result = new LinkedHashMap<UUID, OrderView>();
        for (var courier : affected(event)) {
            for (var item : orders.findSchedule(courier, date, false, null)) {
                result.put(item.order().id(), item.order());
            }
        }
        return result;
    }

    public Map<String, Object> snapshot(Event event, LocalDate date) {
        var versions = new TreeMap<String, Object>();
        current(event, date)
                .forEach((id, order) -> versions.put(id.toString(), order.version().toString()));
        return versions;
    }

    public List<UUID> activate(
            Request request,
            Object computed,
            Map<String, Object> versions,
            LocalDate date,
            UUID commandId,
            Actor actor,
            Clock clock,
            Map<String, Object> result) {
        var event = request.event();
        var affected = affected(event);
        var run =
                runs.findByRequestId(request.requestId())
                        .orElseThrow(InitialPlanValidator::invalid);
        var version = run.getPlanVersion();
        require(
                run.getRunType() == PlanningRunType.REASSIGN
                        && run.getEventType() == event.type()
                        && run.getPlanDate().equals(date)
                        && run.getModelNow().equals(request.now())
                        && run.getAlgorithm().name().equalsIgnoreCase(request.algorithm()));
        var planRoutes = routes.findByPlanningRun_PlanVersion(version);
        var decisions = assignments.findById_PlanVersion(version);
        if (computed instanceof Response response) {
            require(
                    request.requestId().equals(response.requestId())
                            && version.toString().equals(response.planVersion())
                            && response.assignmentsWritten() == decisions.size()
                            && affected.equals(new HashSet<>(response.changedCouriers()))
                            && response.unassigned().isEmpty()
                            && run.getMetrics().equals(response.metrics()));
        } else {
            // После потери ответа или callback используем результат того же request_id из БД.
            require(
                    computed instanceof AssignResponse stored
                            && stored.requestId().equals(request.requestId())
                            && stored.version() == version);
        }
        if (!versions.equals(snapshot(event, date))) {
            throw InitialPlanValidator.stale();
        }
        var original = current(event, date);
        var expected = new HashMap<UUID, UUID>();
        original.forEach((id, order) -> expected.put(id, order.assignment().courierId()));
        var focus = event.orders().getFirst();
        require(event.courier().equals(expected.get(focus)));
        if (event.target() != null) {
            expected.put(focus, event.target());
        }
        var active = new HashMap<UUID, UUID>();
        var decisionsById = new HashMap<UUID, AssignmentEntity>();
        for (var a : decisions) {
            var order = original.get(a.getOrderId());
            require(
                    order != null
                            && a.getSourceOrderVersion().equals(order.version())
                            && expected.get(order.id()).equals(a.getCourierId())
                            && !a.getReasonText().isBlank());
            if (order.id().equals(focus) && event.target() != null) {
                require(
                        a.getReasonCode() == AssignmentReasonCode.MANUAL_DISPATCHER
                                && a.getDecidedBy() == AssignmentDecidedBy.DISPATCHER);
            }
            decisionsById.put(a.getOrderId(), a);
        }
        var late = new ArrayList<UUID>();
        var seen = new HashSet<UUID>();
        long distance = 0;
        int violations = 0;
        for (var route : planRoutes) {
            var courier = route.getCourierId();
            require(
                    affected.contains(courier)
                            && active.put(courier, route.getId()) == null
                            && !route.getActive()
                            && route.getPlanDate().equals(date)
                            && route.getAlgorithm() == run.getAlgorithm());
            validateStops(route, original, decisionsById, seen, late);
            distance += route.getTotalDistanceM();
            violations += route.getViolatedWindows();
        }
        require(seen.equals(decisionsById.keySet()) && seen.contains(focus));
        for (var order : original.values()) {
            require(
                    seen.contains(order.id())
                            || order.status() == ServiceOrderStatus.COMPLETED
                            || order.status() == ServiceOrderStatus.CANCELLED);
        }
        require(
                run.getMetrics().totalDistanceM() == distance
                        && run.getMetrics().violatedWindows() == violations
                        && run.getMetrics().unassignedCount() == 0);
        // Пустой маршрут после передачи последней заявки только деактивируется.
        for (var courier : affected) {
            routes.findConfirmedActive(courier, date)
                    .ifPresent(old -> require(routes.setActive(old.getId(), false) == 1));
        }
        for (var route : active.values()) {
            require(routes.setActive(route, true) == 1);
        }
        events.append(
                BusinessEventType.PLAN_ACTIVATED,
                date,
                null,
                null,
                actor,
                clock.now(),
                clock,
                "Обновлены маршруты представителей",
                Map.of(
                        "order_ids",
                        seen,
                        "plan_version",
                        version,
                        "request_id",
                        request.requestId(),
                        "command_id",
                        commandId));
        result.put("plan_version", version.toString());
        result.put("affected_courier_ids", affected);
        result.put("metrics", run.getMetrics());
        return late;
    }

    private void validateStops(
            RouteEntity route,
            Map<UUID, OrderView> original,
            Map<UUID, AssignmentEntity> decisions,
            Set<UUID> seen,
            List<UUID> late) {
        var courier =
                couriers.findById(route.getCourierId()).orElseThrow(InitialPlanValidator::invalid);
        var list = stops.findById_RouteIdOrderById_SequenceAsc(route.getId());
        require(
                list.size() > 1
                        && list.getFirst().getType() == RouteStopType.OFFICE
                        && list.getFirst().getDistanceFromPrevM() == 0);
        Instant previous = courier.getShiftStart();
        int n = 0, violations = 0;
        long distance = 0;
        for (var stop : list) {
            require(
                    stop.getId().getSequence() == ++n
                            && !stop.getArrivalEta().isBefore(previous)
                            && !stop.getDepartureEta().isAfter(courier.getShiftEnd()));
            previous = stop.getDepartureEta();
            distance += stop.getDistanceFromPrevM();
            if (stop.getType() == RouteStopType.OFFICE) {
                require(
                        courier.getOfficeId().equals(stop.getOfficeId())
                                && stop.getWindowViolationS() == 0);
                continue;
            }
            var order = original.get(stop.getOrderId());
            var decision = decisions.get(stop.getOrderId());
            require(
                    decision != null
                            && route.getId().equals(decision.getRouteId())
                            && courier.getId().equals(decision.getCourierId())
                            && seen.add(order.id()));
            var start =
                    stop.getArrivalEta().isBefore(order.windowFrom())
                            ? order.windowFrom()
                            : stop.getArrivalEta();
            require(
                    !previous.isBefore(start.plusSeconds(order.serviceDurationS()))
                            && stop.getWindowViolationS()
                                    == Math.max(
                                            0,
                                            Duration.between(order.windowTo(), start)
                                                    .getSeconds()));
            if (stop.getWindowViolationS() > 0) {
                violations++;
                if (Set.of(
                                ServiceOrderStatus.ASSIGNED,
                                ServiceOrderStatus.EN_ROUTE,
                                ServiceOrderStatus.ARRIVED)
                        .contains(order.status())) {
                    late.add(order.id());
                }
            }
        }
        require(distance == route.getTotalDistanceM() && violations == route.getViolatedWindows());
    }

    private static void require(boolean valid) {
        if (!valid) {
            throw InitialPlanValidator.invalid();
        }
    }
}
