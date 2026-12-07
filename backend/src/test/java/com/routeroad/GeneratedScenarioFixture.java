package com.routeroad;

import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.simulation.application.interfaces.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;

/** Детерминированный тестовый клиент; никогда не регистрируется в production-контексте. */
final class GeneratedScenarioFixture {
    static UUID id(int seed, String kind) {
        return UUID.nameUUIDFromBytes((seed + ":" + kind).getBytes(StandardCharsets.UTF_8));
    }

    static GeneratedScenario generate(ScenarioGenerationRequest r) {
        var date = r.date();
        var zone = ZoneId.of("Asia/Novosibirsk");
        var office =
                new GeneratedScenario.Office(
                        id(r.seed(), "office"), "Офис", "Адрес офиса", 55d, 82d);
        var couriers = new ArrayList<GeneratedScenario.Courier>();
        for (int i = 1; i <= ((Number) r.config().getOrDefault("n_couriers", 1)).intValue(); i++) {
            couriers.add(
                    new GeneratedScenario.Courier(
                            id(r.seed(), i == 1 ? "courier" : "courier" + i),
                            "Представитель " + i,
                            office.id(),
                            date.atTime(9, 0).atZone(zone).toInstant(),
                            date.atTime(18, 0).atZone(zone).toInstant(),
                            null,
                            true));
        }
        var orders = new ArrayList<GeneratedScenario.Order>();
        for (int i = 1; i <= ((Number) r.config().getOrDefault("n_orders", 2)).intValue(); i++) {
            orders.add(
                    new GeneratedScenario.Order(
                            id(r.seed(), "order" + i),
                            "Клиент " + i,
                            "Адрес " + i,
                            null,
                            "Карта",
                            55d,
                            82d,
                            date.atTime(10, 0).atZone(zone).toInstant(),
                            date.atTime(12, 0).atZone(zone).toInstant(),
                            600,
                            ServiceOrderStatus.NEW,
                            date,
                            1L));
        }
        return new GeneratedScenario(date, r.seed(), r.config(), List.of(office), couriers, orders);
    }

    static GeneratedScenario withOrders(GeneratedScenario s, List<GeneratedScenario.Order> orders) {
        return new GeneratedScenario(
                s.date(), s.seed(), s.config(), s.offices(), s.couriers(), orders);
    }

    private GeneratedScenarioFixture() {}
}
