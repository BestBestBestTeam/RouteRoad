package com.routeroad.simulation.application.service;

import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.simulation.application.interfaces.*;
import com.routeroad.simulation.config.DemoSettings;
import java.time.ZoneId;
import java.util.*;
import java.util.function.Function;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("!context-smoke")
public class GeneratedScenarioValidator {
    private final DemoSettings settings;
    private final CommandDocuments documents;

    public GeneratedScenarioValidator(DemoSettings settings, CommandDocuments documents) {
        this.settings = settings;
        this.documents = documents;
    }

    public void validate(GeneratedScenario result, ScenarioGenerationRequest request, ZoneId zone) {
        require(
                result != null
                        && request.date().equals(result.date())
                        && Objects.equals(result.seed(), request.seed()));
        require(sameConfig(result.config(), request.config()));
        require(result.offices() != null && result.offices().size() == 1);
        require(result.couriers() != null && result.couriers().size() <= settings.maxCouriers);
        require(result.orders() != null && result.orders().size() <= settings.maxOrders);

        count(request.config(), "n_offices", result.offices().size());
        count(request.config(), "n_couriers", result.couriers().size());
        count(request.config(), "n_orders", result.orders().size());
        unique(result.offices(), GeneratedScenario.Office::id);
        unique(result.couriers(), GeneratedScenario.Courier::id);
        unique(result.orders(), GeneratedScenario.Order::id);

        var office = result.offices().getFirst();
        text(office.name());
        text(office.address());
        coordinates(office.lat(), office.lon());

        for (var c : result.couriers()) {
            text(c.name());
            require(office.id().equals(c.officeId()) && c.available() != null);
            require(
                    c.shiftStart() != null
                            && c.shiftEnd() != null
                            && c.shiftStart().isBefore(c.shiftEnd()));
            require(c.shiftStart().atZone(zone).toLocalDate().equals(request.date()));
            if (c.position() != null) {
                coordinates(c.position().lat(), c.position().lon());
                require(c.position().at() != null);
            }
        }

        // Достижимость окон и вместимость смен проверяет расчётчик.
        for (var o : result.orders()) {
            text(o.clientName());
            text(o.address());
            text(o.product());
            coordinates(o.lat(), o.lon());
            require(
                    o.windowFrom() != null
                            && o.windowTo() != null
                            && !o.windowTo().isBefore(o.windowFrom()));
            require(o.windowFrom().atZone(zone).toLocalDate().equals(request.date()));
            require(
                    o.serviceDurationS() != null
                            && o.serviceDurationS() > 0
                            && o.status() == ServiceOrderStatus.NEW);
            require(request.date().equals(o.serviceDate()) && Long.valueOf(1).equals(o.version()));
        }
    }

    private static boolean sameConfig(Map<String, Object> actual, Map<String, Object> expected) {
        if (actual == null) {
            return false;
        }
        try {
            return ScenarioGeneratorConfig.normalizeNumbers(actual)
                    .equals(ScenarioGeneratorConfig.normalizeNumbers(expected));
        } catch (RuntimeException invalid) {
            return false;
        }
    }

    private static void count(Map<String, Object> config, String field, int actual) {
        // Генератор получает все пять параметров. Другие источники импорта могут их опустить.
        if (config.containsKey(field)) {
            require(
                    ((Number) ScenarioGeneratorConfig.normalizeNumbers(config).get(field))
                                    .intValue()
                            == actual);
        }
    }

    private static <T> void unique(List<T> values, Function<T, UUID> id) {
        var seen = new HashSet<UUID>();
        for (var value : values) {
            require(value != null && id.apply(value) != null && seen.add(id.apply(value)));
        }
    }

    private static void coordinates(Double lat, Double lon) {
        require(
                lat != null
                        && lon != null
                        && Double.isFinite(lat)
                        && Double.isFinite(lon)
                        && lat >= -90
                        && lat <= 90
                        && lon >= -180
                        && lon <= 180);
    }

    private static void text(String value) {
        require(value != null && !value.isBlank());
    }

    private static void require(boolean valid) {
        if (!valid) {
            throw new CommandException(
                    500, "INVALID_GENERATED_SCENARIO", "Генератор вернул некорректный сценарий");
        }
    }
}
