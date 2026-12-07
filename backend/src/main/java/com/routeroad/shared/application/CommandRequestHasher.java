package com.routeroad.shared.application;

import com.routeroad.shared.domain.LogicalCommand;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.*;
import java.util.*;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

@Component
public class CommandRequestHasher {
    private final JsonMapper json;

    public CommandRequestHasher(JsonMapper json) {
        this.json = json;
    }

    public Map<String, Object> logical(LogicalCommand input) {
        var parameters = new TreeMap<>(input.parameters());
        if (input.type().equals("ORDER_STATUS")) {
            parameters.putIfAbsent("previous_action_id", null);
        }
        var value = new TreeMap<String, Object>();
        value.put("schema_version", input.schemaVersion());
        value.put("type", input.type());
        value.put("scenario_id", input.scenarioId());
        value.put("target", input.target());
        value.put("parameters", parameters);
        return object(normalize(value));
    }

    public String hash(Map<String, Object> logical) {
        try {
            var bytes =
                    json.writeValueAsString(normalize(logical)).getBytes(StandardCharsets.UTF_8);
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    /** Коллекции сохраняют порядок; нормализация применяется к типам, а не произвольному тексту причины. */
    public Object normalize(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof Map<?, ?> map) {
            var sorted = new TreeMap<String, Object>();
            map.forEach(
                    (k, v) -> {
                        if (!(k instanceof String)) {
                            throw new IllegalArgumentException("JSON object key");
                        }
                        sorted.put((String) k, normalize(v));
                    });
            return sorted;
        }
        if (value instanceof Collection<?> values) {
            return values.stream().map(this::normalize).toList();
        }
        if (value instanceof UUID
                || value instanceof Long
                || value instanceof BigInteger
                || value instanceof LocalDate) {
            return value.toString();
        }
        if (value instanceof Instant at) {
            return at.toString();
        }
        if (value instanceof OffsetDateTime at) {
            return at.toInstant().toString();
        }
        if (value instanceof ZonedDateTime at) {
            return at.toInstant().toString();
        }
        if (value instanceof Double n && !Double.isFinite(n)) {
            throw new IllegalArgumentException("Non-finite JSON number");
        }
        if (value instanceof Float n && !Float.isFinite(n)) {
            throw new IllegalArgumentException("Non-finite JSON number");
        }
        if (value instanceof String || value instanceof Number || value instanceof Boolean) {
            return value;
        }
        throw new IllegalArgumentException("Unsupported logical parameter");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> object(Object value) {
        return (Map<String, Object>) value;
    }
}
