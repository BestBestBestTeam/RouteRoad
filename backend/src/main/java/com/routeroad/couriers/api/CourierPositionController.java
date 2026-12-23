package com.routeroad.couriers.api;

import com.routeroad.auth.infrastructure.security.AccountPrincipal;
import com.routeroad.couriers.application.service.CourierPositionService;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.LogicalCommand;
import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import java.time.Instant;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("!context-smoke")
public class CourierPositionController {
    public record Measurement(
            @NotNull @DecimalMin("-90") @DecimalMax("90") Double lat,
            @NotNull @DecimalMin("-180") @DecimalMax("180") Double lon,
            @NotNull Instant at) {}

    private final BusinessCommandService commands;
    private final CommandDocuments documents;
    private final CourierPositionService positions;

    public CourierPositionController(
            BusinessCommandService commands,
            CommandDocuments documents,
            CourierPositionService positions) {
        this.commands = commands;
        this.documents = documents;
        this.positions = positions;
    }

    @PostMapping("/api/couriers/{id}/position")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void update(
            @PathVariable UUID id,
            @Valid @RequestBody Measurement body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        commands.immediate(
                user.accountId(),
                key,
                new LogicalCommand("COURIER_POSITION", scenario, id, documents.object(body)),
                (actor, clock, commandId) ->
                        positions.update(
                                id,
                                new com.routeroad.shared.api.dto.Position(
                                        body.lat(), body.lon(), body.at()),
                                actor,
                                clock));
    }
}
