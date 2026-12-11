package com.routeroad.planning.application.service;

import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.offices.infrastructure.repository.OfficeRepository;
import com.routeroad.orders.infrastructure.entity.ServiceOrderEntity;
import com.routeroad.planning.application.interfaces.*;
import com.routeroad.planning.domain.*;
import com.routeroad.planning.infrastructure.entity.*;
import com.routeroad.planning.infrastructure.repository.*;
import com.routeroad.shared.application.exception.CommandException;
import java.time.Duration;
import java.util.*;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

/** Проверяет область, версии и бизнес-целостность; не повторяет математический решатель Python. */
@Service
@Profile("!context-smoke")
public class InitialPlanValidator {
    public record Checked(
            PlanningRunEntity run, List<RouteEntity> routes, List<AssignmentEntity> assignments) {}

    private final PlanningRunRepository runs;
    private final RouteRepository routes;
    private final RouteStopRepository stops;
    private final AssignmentRepository assignments;
    private final CourierRepository couriers;
    private final OfficeRepository offices;

    public InitialPlanValidator(
            PlanningRunRepository runs,
            RouteRepository routes,
            RouteStopRepository stops,
            AssignmentRepository assignments,
            CourierRepository couriers,
            OfficeRepository offices) {
        this.runs = runs;
        this.routes = routes;
        this.stops = stops;
        this.assignments = assignments;
        this.couriers = couriers;
        this.offices = offices;
    }

    public Checked validate(
            AssignRequest request,
            AssignResponse response,
            Map<String, Object> sourceVersions,
            List<ServiceOrderEntity> current) {
        require(response != null && request.requestId().equals(response.requestId()));
        long version = response.version();
        var run = runs.findById(version).orElseThrow(InitialPlanValidator::invalid);
        require(
                run.getRequestId().equals(request.requestId())
                        && run.getRunType() == PlanningRunType.ASSIGN
                        && run.getEventType() == null
                        && run.getPlanDate().equals(request.scope().date())
                        && run.getModelNow().equals(request.now())
                        && run.getAlgorithm().name().equalsIgnoreCase(request.algorithm()));
        var byOrder =
                current.stream()
                        .collect(Collectors.toMap(ServiceOrderEntity::getId, Function.identity()));
        if (!byOrder.keySet().stream()
                .map(UUID::toString)
                .collect(Collectors.toSet())
                .equals(sourceVersions.keySet())) {
            throw stale();
        }
        for (var order : current) {
            if (!order.getVersion()
                    .toString()
                    .equals(sourceVersions.get(order.getId().toString()))) {
                throw stale();
            }
            require(order.getVersion() < Long.MAX_VALUE);
        }
        var decisions = assignments.findById_PlanVersion(version);
        require(!assignments.existsRefusedAssignment(version, request.scope().date()));
        require(
                decisions.size() == current.size()
                        && response.assignmentsWritten() == decisions.size());
        var decisionsByOrder = new HashMap<UUID, AssignmentEntity>();
        var unassigned = new HashMap<UUID, AssignResponse.Unassigned>();
        require(response.unassigned() != null);
        for (var item : response.unassigned()) {
            require(
                    item != null
                            && item.orderId() != null
                            && unassigned.put(item.orderId(), item) == null);
        }
        var planRoutes = routes.findByPlanningRun_PlanVersion(version);
        require(planRoutes.size() == response.routesWritten());
        var byRoute =
                planRoutes.stream()
                        .collect(Collectors.toMap(RouteEntity::getId, Function.identity()));
        for (var decision : decisions) {
            var order = byOrder.get(decision.getOrderId());
            require(order != null && decisionsByOrder.put(order.getId(), decision) == null);
            if (!order.getVersion().equals(decision.getSourceOrderVersion())) {
                throw stale();
            }
            require(
                    decision.getDecidedBy() == AssignmentDecidedBy.SYSTEM
                            && decision.getReasonText() != null
                            && !decision.getReasonText().isBlank());
            if (decision.getCourierId() == null) {
                var item = unassigned.remove(order.getId());
                require(
                        decision.getRouteId() == null
                                && item != null
                                && decision.getReasonCode().name().equals(item.reasonCode())
                                && decision.getReasonText().equals(item.reasonText())
                                && Set.of(
                                                AssignmentReasonCode.NO_CAPACITY,
                                                AssignmentReasonCode.WINDOW_INFEASIBLE,
                                                AssignmentReasonCode.DEFER_NEXT_DAY)
                                        .contains(decision.getReasonCode()));
            } else {
                var route = byRoute.get(decision.getRouteId());
                require(
                        route != null
                                && route.getCourierId().equals(decision.getCourierId())
                                && Set.of(
                                                AssignmentReasonCode.NEAREST,
                                                AssignmentReasonCode.FREE_WINDOW,
                                                AssignmentReasonCode.OPTIMIZED)
                                        .contains(decision.getReasonCode()));
            }
        }
        require(unassigned.isEmpty());
        var seenOrders = new HashSet<UUID>();
        var seenCouriers = new HashSet<UUID>();
        long distance = 0;
        long violations = 0;
        // Остановки загружаются одним запросом; количество запросов не растёт с числом остановок.
        var allStops =
                planRoutes.isEmpty()
                        ? List.<RouteStopEntity>of()
                        : stops.findById_RouteIdInOrderById_RouteIdAscId_SequenceAsc(
                                byRoute.keySet());
        var byRouteStops =
                allStops.stream().collect(Collectors.groupingBy(s -> s.getId().getRouteId()));
        var courierMap =
                couriers
                        .findAllById(planRoutes.stream().map(RouteEntity::getCourierId).toList())
                        .stream()
                        .collect(Collectors.toMap(c -> c.getId(), Function.identity()));
        var officeIds = offices.findAll().stream().map(o -> o.getId()).collect(Collectors.toSet());
        for (var route : planRoutes) {
            var courier = courierMap.get(route.getCourierId());
            require(
                    Boolean.FALSE.equals(route.getActive())
                            && seenCouriers.add(route.getCourierId())
                            && route.getPlanDate().equals(request.scope().date())
                            && route.getAlgorithm() == run.getAlgorithm()
                            && courier != null
                            && Boolean.TRUE.equals(courier.getAvailable())
                            && request.now().isBefore(courier.getShiftEnd()));
            var routeStops = byRouteStops.getOrDefault(route.getId(), List.of());
            require(!routeStops.isEmpty());
            long routeDistance = 0;
            long routeViolations = 0;
            var previous =
                    request.now().isAfter(courier.getShiftStart())
                            ? request.now()
                            : courier.getShiftStart();
            int sequence = 0;
            for (var stop : routeStops) {
                require(
                        stop.getId().getSequence() == ++sequence
                                && !stop.getArrivalEta().isBefore(previous)
                                && !stop.getDepartureEta().isBefore(stop.getArrivalEta())
                                && !stop.getDepartureEta().isAfter(courier.getShiftEnd()));
                if (sequence == 1) {
                    require(
                            stop.getType() == RouteStopType.OFFICE
                                    && stop.getDistanceFromPrevM() == 0);
                }
                if (stop.getType() == RouteStopType.OFFICE) {
                    require(
                            stop.getOrderId() == null
                                    && courier.getOfficeId().equals(stop.getOfficeId())
                                    && officeIds.contains(stop.getOfficeId())
                                    && stop.getWindowViolationS() == 0);
                } else {
                    var order = byOrder.get(stop.getOrderId());
                    var decision = decisionsByOrder.get(stop.getOrderId());
                    require(
                            order != null
                                    && decision != null
                                    && route.getId().equals(decision.getRouteId())
                                    && seenOrders.add(order.getId())
                                    && stop.getOfficeId() == null);
                    var start =
                            stop.getArrivalEta().isAfter(order.getWindowFrom())
                                    ? stop.getArrivalEta()
                                    : order.getWindowFrom();
                    require(
                            !stop.getDepartureEta()
                                    .isBefore(start.plusSeconds(order.getServiceDurationS())));
                    long late =
                            Math.max(0, Duration.between(order.getWindowTo(), start).getSeconds());
                    require(stop.getWindowViolationS() == late);
                    if (late > 0) {
                        routeViolations++;
                    }
                }
                routeDistance += stop.getDistanceFromPrevM();
                previous = stop.getDepartureEta();
            }
            require(
                    routeDistance == route.getTotalDistanceM()
                            && routeViolations == route.getViolatedWindows());
            distance += routeDistance;
            violations += routeViolations;
        }
        long assigned = decisions.stream().filter(d -> d.getCourierId() != null).count();
        require(seenOrders.size() == assigned);
        var metrics = run.getMetrics();
        require(
                metrics != null
                        && metrics.equals(response.metrics())
                        && metrics.totalDistanceM() >= 0
                        && metrics.violatedWindows() >= 0
                        && metrics.unassignedCount() >= 0
                        && metrics.solveTimeMs() >= 0
                        && metrics.totalDistanceM() == distance
                        && metrics.violatedWindows() == violations
                        && metrics.unassignedCount() == decisions.size() - assigned);
        return new Checked(run, planRoutes, decisions);
    }

    private static void require(boolean condition) {
        if (!condition) {
            throw invalid();
        }
    }

    public static CommandException invalid() {
        return new CommandException(500, "INVALID_PLAN", "Сохранённый план не прошёл проверку");
    }

    public static CommandException stale() {
        return new CommandException(
                409, "VERSION_CONFLICT", "Исходные данные изменились во время расчёта");
    }
}
