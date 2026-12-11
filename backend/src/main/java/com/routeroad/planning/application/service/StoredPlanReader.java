package com.routeroad.planning.application.service;

import com.routeroad.planning.application.interfaces.AssignResponse;
import com.routeroad.planning.infrastructure.repository.*;
import java.util.Optional;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Повтор после потери HTTP-ответа использует неизменяемый результат того же request_id. */
@Service
@Profile("!context-smoke")
public class StoredPlanReader {
    private final PlanningRunRepository runs;
    private final RouteRepository routes;
    private final AssignmentRepository assignments;

    public StoredPlanReader(
            PlanningRunRepository runs, RouteRepository routes, AssignmentRepository assignments) {
        this.runs = runs;
        this.routes = routes;
        this.assignments = assignments;
    }

    @Transactional(
            readOnly = true,
            isolation = org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public Optional<AssignResponse> find(UUID requestId) {
        return runs.findByRequestId(requestId)
                .map(
                        run -> {
                            var decisions = assignments.findById_PlanVersion(run.getPlanVersion());
                            var unassigned =
                                    decisions.stream()
                                            .filter(d -> d.getCourierId() == null)
                                            .map(
                                                    d ->
                                                            new AssignResponse.Unassigned(
                                                                    d.getOrderId(),
                                                                    d.getReasonCode().name(),
                                                                    d.getReasonText()))
                                            .toList();
                            return new AssignResponse(
                                    run.getRequestId(),
                                    run.getPlanVersion().toString(),
                                    routes.findByPlanningRun_PlanVersion(run.getPlanVersion())
                                            .size(),
                                    decisions.size(),
                                    unassigned,
                                    run.getMetrics());
                        });
    }
}
