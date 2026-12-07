package com.routeroad.simulation.api;

import com.routeroad.auth.infrastructure.security.AccountPrincipal;
import com.routeroad.shared.api.dto.OperationAccepted;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.LogicalCommand;
import com.routeroad.simulation.api.dto.ScenarioRequests;
import jakarta.validation.Valid;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("!context-smoke")
public class ScenarioController {
    private final BusinessCommandService commands;

    public ScenarioController(BusinessCommandService commands) {
        this.commands = commands;
    }

    @PostMapping("/api/demo/scenarios")
    @ResponseStatus(org.springframework.http.HttpStatus.ACCEPTED)
    public OperationAccepted load(
            @Valid @RequestBody ScenarioRequests.Load body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            Authentication authentication) {
        var parameters = new LinkedHashMap<String, Object>();
        parameters.put("date", body.date());
        parameters.put("seed", body.seed());
        var principal = (AccountPrincipal) authentication.getPrincipal();
        return commands.accept(
                principal.accountId(),
                key,
                new LogicalCommand("SCENARIO_LOAD", scenario, null, parameters));
    }

    @PostMapping("/api/demo/reset")
    @ResponseStatus(org.springframework.http.HttpStatus.ACCEPTED)
    public OperationAccepted reset(
            @RequestBody(required = false) String body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            Authentication authentication) {
        if (body != null && !body.isBlank()) {
            throw new com.routeroad.shared.application.exception.CommandException(
                    400, "INVALID_REQUEST", "Тело запроса не требуется");
        }
        var principal = (AccountPrincipal) authentication.getPrincipal();
        return commands.accept(
                principal.accountId(),
                key,
                new LogicalCommand("SCENARIO_RESET", scenario, null, Map.of()));
    }
}
