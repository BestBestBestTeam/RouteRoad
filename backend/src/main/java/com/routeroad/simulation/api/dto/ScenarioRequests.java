package com.routeroad.simulation.api.dto;

import jakarta.validation.constraints.NotNull;
import java.time.LocalDate;
import tools.jackson.core.*;
import tools.jackson.databind.*;
import tools.jackson.databind.annotation.JsonDeserialize;

public final class ScenarioRequests {
    private ScenarioRequests() {}

    public record Load(
            @NotNull LocalDate date, @JsonDeserialize(using = Seed.class) Integer seed) {}

    /** Seed — integer; дробь или строка не должны молча преобразовываться в другой сценарий. */
    public static final class Seed extends ValueDeserializer<Integer> {
        @Override
        public Integer deserialize(JsonParser parser, DeserializationContext context)
                throws JacksonException {
            if (parser.currentToken() != JsonToken.VALUE_NUMBER_INT) {
                return context.reportInputMismatch(Integer.class, "Integer seed required");
            }
            return parser.getIntValue();
        }
    }
}
