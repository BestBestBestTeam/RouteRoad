package com.routeroad.simulation.config;

import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.simulation.application.interfaces.ScenarioGeneratorConfig;
import java.time.*;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/** Учебные мутации требуют явного включения; время начала дня не выбирается скрыто. */
@Component
@Profile("!context-smoke")
public class DemoSettings {
    private final boolean enabled;
    private final String start;
    private final ZoneId zone;
    private final double speed;
    private final String config;
    private final JsonMapper json;
    private final CommandDocuments documents;
    public final int maxOrders;
    public final int maxCouriers;

    public DemoSettings(
            @Value("${routeroad.demo.enabled:false}") boolean enabled,
            @Value("${routeroad.demo.workday-start:}") String start,
            @Value("${routeroad.demo.zone:Asia/Novosibirsk}") String zone,
            @Value("${routeroad.demo.speed:0}") double speed,
            @Value("${routeroad.demo.generator-config:{}}") String config,
            @Value("${routeroad.demo.max-orders:10000}") int maxOrders,
            @Value("${routeroad.demo.max-couriers:1000}") int maxCouriers,
            JsonMapper json,
            CommandDocuments documents) {
        if (!Double.isFinite(speed) || speed < 0 || maxOrders < 0 || maxCouriers < 0) {
            throw new IllegalArgumentException("Invalid demo limits");
        }
        this.enabled = enabled;
        this.start = start;
        this.zone = ZoneId.of(zone);
        this.speed = speed;
        this.config = config;
        this.json = json;
        this.documents = documents;
        this.maxOrders = maxOrders;
        this.maxCouriers = maxCouriers;
    }

    public void requireEnabled() {
        if (!enabled) {
            throw new CommandException(403, "FORBIDDEN", "Учебные операции выключены");
        }
    }

    public ZoneId zone() {
        return zone;
    }

    public double speed() {
        return speed;
    }

    public Instant dayStart(LocalDate date) {
        if (start.isBlank()) {
            throw new CommandException(
                    503, "DEMO_NOT_CONFIGURED", "Не настроено модельное начало дня");
        }
        return date.atTime(LocalTime.parse(start)).atZone(zone).toInstant();
    }

    public Map<String, Object> generatorConfig() {
        try {
            var values = configuredValues();
            initialAlgorithm(values);
            values.remove("algorithm");
            return ScenarioGeneratorConfig.effective(values).asMap();
        } catch (RuntimeException invalid) {
            throw new CommandException(
                    400, "VALIDATION_ERROR", "Некорректная конфигурация генератора");
        }
    }

    /** Алгоритм используется при сохранении сценария и исключается из запроса генератора. */
    public String initialAlgorithm() {
        return initialAlgorithm(configuredValues());
    }

    private String initialAlgorithm(Map<String, Object> values) {
        Object value = values.getOrDefault("algorithm", "greedy");
        if (!(value instanceof String algorithm)
                || !Set.of("greedy", "ortools").contains(algorithm)) {
            throw new CommandException(400, "VALIDATION_ERROR", "Некорректная настройка алгоритма");
        }
        return algorithm;
    }

    private Map<String, Object> configuredValues() {
        var tree = json.readTree(config.isBlank() ? "{}" : config);
        if (tree == null || !tree.isObject()) {
            throw new IllegalArgumentException("Generator config must be an object");
        }
        return documents.object(tree);
    }
}
