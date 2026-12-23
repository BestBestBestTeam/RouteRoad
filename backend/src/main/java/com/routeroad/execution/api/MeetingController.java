package com.routeroad.execution.api;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.auth.infrastructure.security.AccountPrincipal;
import com.routeroad.execution.application.service.MeetingService;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.planning.application.interfaces.AssignResponse.DecimalVersion;
import com.routeroad.shared.api.dto.OperationAccepted;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.LogicalCommand;
import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import java.time.*;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.annotation.JsonDeserialize;

@RestController
@Profile("!context-smoke")
@RequestMapping("/api")
public class MeetingController {
    public record Status(
            @NotNull ServiceOrderStatus status,
            @NotNull @JsonProperty("occurred_at") Instant occurredAt,
            @NotNull
                    @JsonProperty("base_version")
                    @JsonDeserialize(using = DecimalVersion.class)
                    @Pattern(regexp = "[1-9][0-9]{0,18}")
                    String baseVersion,
            @JsonProperty("previous_action_id") UUID previousActionId,
            @Size(max = 500) String reason) {}

    public record Refusal(
            @NotBlank @Size(min = 3, max = 500) String reason,
            @NotNull @JsonProperty("occurred_at") Instant occurredAt,
            @NotNull
                    @JsonProperty("base_version")
                    @JsonDeserialize(using = DecimalVersion.class)
                    @Pattern(regexp = "[1-9][0-9]{0,18}")
                    String baseVersion) {}

    public record DayRefusal(
            @NotNull LocalDate date,
            @NotNull @JsonProperty("occurred_at") Instant occurredAt,
            @NotBlank @Size(min = 3, max = 500) String reason) {}

    public record Delay(
            @Min(60) @Max(14400) @JsonProperty("delay_s") int seconds,
            @NotNull @JsonProperty("occurred_at") Instant occurredAt,
            @NotNull
                    @JsonProperty("base_version")
                    @JsonDeserialize(using = DecimalVersion.class)
                    @Pattern(regexp = "[1-9][0-9]{0,18}")
                    String baseVersion) {}

    public record Transfer(
            @NotNull @JsonProperty("alert_id") UUID alert,
            @NotNull @JsonProperty("target_courier_id") UUID target,
            @NotNull
                    @JsonProperty("base_version")
                    @JsonDeserialize(using = DecimalVersion.class)
                    @Pattern(regexp = "[1-9][0-9]{0,18}")
                    String baseVersion,
            @Size(max = 500) String reason) {}

    private final BusinessCommandService commands;
    private final CommandDocuments documents;
    private final MeetingService meetings;
    private final com.routeroad.execution.application.service.StatusCommandService statuses;

    public MeetingController(
            BusinessCommandService commands,
            CommandDocuments documents,
            MeetingService meetings,
            com.routeroad.execution.application.service.StatusCommandService statuses) {
        this.commands = commands;
        this.documents = documents;
        this.meetings = meetings;
        this.statuses = statuses;
    }

    private LogicalCommand command(String type, UUID scenario, UUID id, Object body) {
        return new LogicalCommand(type, scenario, id, documents.object(body));
    }

    @PostMapping("/orders/{id}/status")
    public JsonNode status(
            @PathVariable UUID id,
            @Valid @RequestBody Status body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        return statuses.online(user.accountId(), key, scenario, id, body);
    }

    @PostMapping("/orders/{id}/refusal")
    public JsonNode refuse(
            @PathVariable UUID id,
            @Valid @RequestBody Refusal body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        return commands.immediate(
                user.accountId(),
                key,
                command("ORDER_REFUSED", scenario, id, body),
                (actor, clock, commandId) -> meetings.refuse(id, body, actor, clock, commandId));
    }

    @PostMapping("/couriers/{id}/refusal")
    public JsonNode refuseDay(
            @PathVariable UUID id,
            @Valid @RequestBody DayRefusal body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        return commands.immediate(
                user.accountId(),
                key,
                command("COURIER_REFUSED", scenario, id, body),
                (actor, clock, commandId) -> meetings.refuseDay(id, body, actor, clock, commandId));
    }

    @PostMapping("/orders/{id}/delay")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public OperationAccepted delay(
            @PathVariable UUID id,
            @Valid @RequestBody Delay body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        return commands.accept(
                user.accountId(), key, command("COURIER_DELAYED", scenario, id, body));
    }

    @PostMapping("/orders/{id}/reassignment")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public OperationAccepted transfer(
            @PathVariable UUID id,
            @Valid @RequestBody Transfer body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @RequestHeader("Idempotency-Key") UUID key,
            @AuthenticationPrincipal AccountPrincipal user) {
        return commands.accept(
                user.accountId(), key, command("MANUAL_REASSIGN", scenario, id, body));
    }
}
