package com.routeroad.planning.api;

import com.routeroad.auth.infrastructure.security.AccountPrincipal;
import com.routeroad.shared.api.dto.OperationAccepted;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.LogicalCommand;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import java.time.LocalDate;
import java.util.Map;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("!context-smoke")
public class PlanningController {
    public record Request(
            @NotNull LocalDate date, @Pattern(regexp = "greedy|ortools") String algorithm) {}

    private final BusinessCommandService commands;

    public PlanningController(BusinessCommandService commands) {
        this.commands = commands;
    }

    @PostMapping("/api/planning-jobs")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public OperationAccepted start(
            @Valid @RequestBody Request body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            Authentication authentication) {
        var actor = (AccountPrincipal) authentication.getPrincipal();
        return commands.accept(
                actor.accountId(),
                key,
                new LogicalCommand(
                        "INITIAL_PLANNING",
                        scenario,
                        null,
                        Map.of(
                                "date",
                                body.date(),
                                "algorithm",
                                body.algorithm() == null ? "greedy" : body.algorithm())));
    }
}
