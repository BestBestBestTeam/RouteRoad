package com.routeroad.scenario.application.interfaces;

import java.math.BigDecimal;
import java.util.*;

/** Полностью разрешённые параметры Python-генератора; ограничения импорта сценария независимы. */
public record ScenarioGeneratorConfig(
        int orders,
        int couriers,
        String windowWidth,
        int offices,
        double speedKmh,
        String pointSource) {
    public static final String DEFAULT_POINT_SOURCE = "roads";
    private static final Set<String> KEYS =
            Set.of(
                    "n_orders",
                    "n_couriers",
                    "window_width",
                    "n_offices",
                    "speed_kmh",
                    "point_source");

    public ScenarioGeneratorConfig {
        if (orders < 1
                || orders > 200
                || couriers < 1
                || couriers > 50
                || !Set.of("tight", "medium", "loose").contains(windowWidth)
                || !Set.of("roads", "random").contains(pointSource)
                || offices != 1
                || !Double.isFinite(speedKmh)
                || speedKmh <= 0
                || speedKmh > 120) {
            throw new IllegalArgumentException("Invalid generator configuration");
        }
    }

    public static ScenarioGeneratorConfig effective(Map<String, Object> input) {
        if (!KEYS.containsAll(input.keySet())) {
            throw new IllegalArgumentException("Unknown generator setting");
        }
        return new ScenarioGeneratorConfig(
                integer(input.getOrDefault("n_orders", 20)),
                integer(input.getOrDefault("n_couriers", 5)),
                text(input.getOrDefault("window_width", "medium")),
                integer(input.getOrDefault("n_offices", 1)),
                number(input.getOrDefault("speed_kmh", 30.0)),
                text(input.getOrDefault("point_source", DEFAULT_POINT_SOURCE)));
    }

    public Map<String, Object> asMap() {
        return Map.of(
                "n_orders",
                orders,
                "n_couriers",
                couriers,
                "window_width",
                windowWidth,
                "n_offices",
                offices,
                "speed_kmh",
                speedKmh,
                "point_source",
                pointSource);
    }

    /** Не заполняет пропуски ответа и не удаляет неизвестные поля: они должны нарушить сравнение. */
    public static Map<String, Object> normalizeNumbers(Map<String, Object> values) {
        var result = new LinkedHashMap<>(values);
        for (String key : List.of("n_orders", "n_couriers", "n_offices")) {
            if (result.containsKey(key)) {
                result.put(key, integer(result.get(key)));
            }
        }
        if (result.containsKey("speed_kmh")) {
            result.put("speed_kmh", number(result.get("speed_kmh")));
        }
        return result;
    }

    private static String text(Object value) {
        if (!(value instanceof String text)) {
            throw new IllegalArgumentException("String setting required");
        }
        return text;
    }

    private static int integer(Object value) {
        if (!(value instanceof Number)) {
            throw new IllegalArgumentException("Integer setting required");
        }
        return new BigDecimal(value.toString()).intValueExact();
    }

    private static double number(Object value) {
        if (!(value instanceof Number n) || !Double.isFinite(n.doubleValue())) {
            throw new IllegalArgumentException("Finite numeric setting required");
        }
        return n.doubleValue();
    }
}
