package com.routeroad.planning.application.interfaces;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.planning.infrastructure.entity.PlanningMetrics;
import com.routeroad.shared.application.exception.CommandException;
import java.util.List;
import java.util.UUID;

public record AssignResponse(
        @JsonProperty("request_id") UUID requestId,
        @JsonProperty("plan_version")
                @tools.jackson.databind.annotation.JsonDeserialize(using = DecimalVersion.class)
                String planVersion,
        @JsonProperty("routes_written") int routesWritten,
        @JsonProperty("assignments_written") int assignmentsWritten,
        List<Unassigned> unassigned,
        PlanningMetrics metrics) {
    public record Unassigned(
            @JsonProperty("order_id") UUID orderId,
            @JsonProperty("reason_code") String reasonCode,
            @JsonProperty("reason_text") String reasonText) {}

    public long version() {
        try {
            if (planVersion == null || !planVersion.matches("[1-9][0-9]*")) {
                throw new IllegalArgumentException();
            }
            return Long.parseLong(planVersion);
        } catch (IllegalArgumentException invalid) {
            throw new CommandException(500, "INVALID_PLAN", "Расчётчик вернул некорректный план");
        }
    }

    /** Long на проводе обязан быть строкой, иначе JavaScript может потерять точность до Java. */
    public static final class DecimalVersion
            extends tools.jackson.databind.ValueDeserializer<String> {
        @Override
        public String deserialize(
                tools.jackson.core.JsonParser parser,
                tools.jackson.databind.DeserializationContext context) {
            if (parser.currentToken() != tools.jackson.core.JsonToken.VALUE_STRING) {
                return context.reportInputMismatch(String.class, "Decimal string version required");
            }
            String value = parser.getString();
            try {
                if (!value.matches("[1-9][0-9]*") || Long.parseLong(value) <= 0) {
                    throw new IllegalArgumentException();
                }
            } catch (IllegalArgumentException invalid) {
                return context.reportInputMismatch(
                        String.class, "Positive bigint version required");
            }
            return value;
        }
    }
}
