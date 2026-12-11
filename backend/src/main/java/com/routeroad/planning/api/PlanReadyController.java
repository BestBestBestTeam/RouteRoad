package com.routeroad.planning.api;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.planning.application.service.PlanningReadyService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

/** Внутренняя ручка защищена отдельной stateless SecurityFilterChain, а не пользовательской сессией. */
@RestController
@Profile("!context-smoke")
public class PlanReadyController {
    public record Request(
            @JsonProperty("plan_version")
                    @NotNull
                    @Pattern(regexp = "[1-9][0-9]*")
                    @tools.jackson.databind.annotation.JsonDeserialize(
                            using =
                                    com.routeroad.planning.application.interfaces.AssignResponse
                                            .DecimalVersion.class)
                    String planVersion) {}

    private final PlanningReadyService ready;

    public PlanReadyController(PlanningReadyService ready) {
        this.ready = ready;
    }

    @PostMapping("/plans/ready")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void ready(
            @Valid @RequestBody Request request,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("X-Execution-Token") UUID token) {
        long version;
        try {
            version = Long.parseLong(request.planVersion());
        } catch (NumberFormatException invalid) {
            throw new com.routeroad.shared.application.exception.CommandException(
                    400, "INVALID_REQUEST", "Некорректная версия плана");
        }
        ready.ready(version, scenario, token);
    }
}
