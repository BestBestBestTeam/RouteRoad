package com.routeroad;

import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.simulation.application.interfaces.*;
import com.routeroad.simulation.application.service.GeneratedScenarioValidator;
import com.routeroad.simulation.config.DemoSettings;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;
import java.time.*;
import java.util.*;
import static org.assertj.core.api.Assertions.*;

class GeneratedScenarioValidatorTests {
    private final JsonMapper json = JsonMapper.builder().build();
    private final CommandDocuments documents = new CommandDocuments(json);
    private final DemoSettings settings =
            new DemoSettings(true, "08:00", "Asia/Novosibirsk", 0, "{}", 100, 10, json, documents);
    private final GeneratedScenarioValidator validator =
            new GeneratedScenarioValidator(settings, documents);
    private final ScenarioGenerationRequest request =
            new ScenarioGenerationRequest(LocalDate.of(2099, 11, 9), 42, Map.of("speed_kmh", 30.0));
    private final ZoneId zone = ZoneId.of("Asia/Novosibirsk");

    private void reject(GeneratedScenario scenario) {
        assertThatThrownBy(() -> validator.validate(scenario, request, zone))
                .isInstanceOf(CommandException.class);
    }

    @Test
    void validAndZeroOrderAndUnserviceableOrdersAreAccepted() {
        var value = GeneratedScenarioFixture.generate(request);
        validator.validate(value, request, zone);
        validator.validate(GeneratedScenarioFixture.withOrders(value, List.of()), request, zone);
        var o = value.orders().getFirst();
        var impossible =
                new GeneratedScenario.Order(
                        o.id(),
                        o.clientName(),
                        o.address(),
                        null,
                        o.product(),
                        o.lat(),
                        o.lon(),
                        o.windowFrom(),
                        o.windowTo(),
                        Integer.MAX_VALUE,
                        o.status(),
                        o.serviceDate(),
                        1L);
        validator.validate(
                GeneratedScenarioFixture.withOrders(value, List.of(impossible)), request, zone);
    }

    @Test
    void wrongDateSeedConfigMissingOfficeAndDuplicateIdsAreRejected() {
        var s = GeneratedScenarioFixture.generate(request);
        reject(null);
        reject(
                new GeneratedScenario(
                        request.date().plusDays(1),
                        42,
                        s.config(),
                        s.offices(),
                        s.couriers(),
                        s.orders()));
        reject(
                new GeneratedScenario(
                        s.date(), 43, s.config(), s.offices(), s.couriers(), s.orders()));
        reject(
                new GeneratedScenario(
                        s.date(), 42, Map.of(), s.offices(), s.couriers(), s.orders()));
        reject(
                new GeneratedScenario(
                        s.date(), 42, s.config(), List.of(), s.couriers(), s.orders()));
        reject(
                GeneratedScenarioFixture.withOrders(
                        s, List.of(s.orders().getFirst(), s.orders().getFirst())));
    }

    @Test
    void wrongCourierReferenceCoordinatesAndShiftAreRejected() {
        var s = GeneratedScenarioFixture.generate(request);
        var c = s.couriers().getFirst();
        reject(
                new GeneratedScenario(
                        s.date(),
                        42,
                        s.config(),
                        s.offices(),
                        List.of(
                                new GeneratedScenario.Courier(
                                        c.id(),
                                        c.name(),
                                        UUID.randomUUID(),
                                        c.shiftStart(),
                                        c.shiftEnd(),
                                        null,
                                        true)),
                        s.orders()));
        reject(
                new GeneratedScenario(
                        s.date(),
                        42,
                        s.config(),
                        List.of(
                                new GeneratedScenario.Office(
                                        s.offices().getFirst().id(),
                                        "Office",
                                        "Address",
                                        Double.NaN,
                                        82d)),
                        s.couriers(),
                        s.orders()));
        reject(
                new GeneratedScenario(
                        s.date(),
                        42,
                        s.config(),
                        s.offices(),
                        List.of(
                                new GeneratedScenario.Courier(
                                        c.id(),
                                        c.name(),
                                        c.officeId(),
                                        c.shiftEnd(),
                                        c.shiftStart(),
                                        null,
                                        true)),
                        s.orders()));
    }

    @Test
    void wrongOrderFieldsAreRejected() {
        var s = GeneratedScenarioFixture.generate(request);
        var o = s.orders().getFirst();
        for (var bad :
                List.of(
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                "  ",
                                null,
                                o.product(),
                                o.lat(),
                                o.lon(),
                                o.windowFrom(),
                                o.windowTo(),
                                600,
                                o.status(),
                                o.serviceDate(),
                                1L),
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                o.address(),
                                null,
                                o.product(),
                                91d,
                                o.lon(),
                                o.windowFrom(),
                                o.windowTo(),
                                600,
                                o.status(),
                                o.serviceDate(),
                                1L),
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                o.address(),
                                null,
                                o.product(),
                                o.lat(),
                                o.lon(),
                                o.windowTo(),
                                o.windowFrom(),
                                600,
                                o.status(),
                                o.serviceDate(),
                                1L),
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                o.address(),
                                null,
                                o.product(),
                                o.lat(),
                                o.lon(),
                                o.windowFrom(),
                                o.windowTo(),
                                0,
                                o.status(),
                                o.serviceDate(),
                                1L),
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                o.address(),
                                null,
                                o.product(),
                                o.lat(),
                                o.lon(),
                                o.windowFrom(),
                                o.windowTo(),
                                600,
                                o.status(),
                                o.serviceDate(),
                                0L),
                        new GeneratedScenario.Order(
                                o.id(),
                                o.clientName(),
                                o.address(),
                                null,
                                o.product(),
                                o.lat(),
                                o.lon(),
                                o.windowFrom(),
                                o.windowTo(),
                                600,
                                com.routeroad.orders.domain.ServiceOrderStatus.ASSIGNED,
                                o.serviceDate(),
                                1L))) {
            reject(GeneratedScenarioFixture.withOrders(s, List.of(bad)));
        }
    }

    @Test
    void configuredSizeLimitIsEnforced() {
        var limited =
                new GeneratedScenarioValidator(
                        new DemoSettings(
                                true, "08:00", zone.getId(), 0, "{}", 1, 10, json, documents),
                        documents);
        assertThatThrownBy(
                        () ->
                                limited.validate(
                                        GeneratedScenarioFixture.generate(request), request, zone))
                .isInstanceOf(CommandException.class);
    }
}
