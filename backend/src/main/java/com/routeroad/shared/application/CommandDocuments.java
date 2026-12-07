package com.routeroad.shared.application;

import com.routeroad.shared.api.dto.Clock;
import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.stereotype.Component;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** JSONB хранит исполнение отдельно от неизменяемого logical и контрактного публичного результата. */
@Component
public class CommandDocuments {
    private final JsonMapper json;

    public CommandDocuments(JsonMapper json) {
        this.json = json;
    }

    public <T> T convert(Object value, Class<T> type) {
        return json.convertValue(value, type);
    }

    public JsonNode tree(Object value) {
        return json.valueToTree(value);
    }

    public Map<String, Object> object(Object value) {
        return json.convertValue(value, new TypeReference<LinkedHashMap<String, Object>>() {});
    }

    public Map<String, Object> section(Map<String, Object> request, String key) {
        Object value = request.get(key);
        return value == null ? new LinkedHashMap<>() : object(value);
    }

    public Map<String, Object> execution(
            Map<String, Object> request, Map<String, Object> execution) {
        var copy = object(request);
        copy.put("execution", execution);
        return copy;
    }

    public Clock clock(Object value) {
        return json.convertValue(value, Clock.class);
    }

    public JsonNode error(String code, String message) {
        return tree(Map.of("code", code, "message", message, "details", Map.of()));
    }
}
