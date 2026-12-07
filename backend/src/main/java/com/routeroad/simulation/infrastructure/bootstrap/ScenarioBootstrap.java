package com.routeroad.simulation.infrastructure.bootstrap;

import com.routeroad.simulation.application.service.ScenarioBootstrapService;
import java.time.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

/** Подготавливает лишь служебное поколение; офисы, заявки и аккаунты здесь не генерируются. */
@Component
@Profile("!context-smoke")
@Order(1)
@ConditionalOnProperty(name = "routeroad.bootstrap.scenario.enabled", havingValue = "true")
public class ScenarioBootstrap implements ApplicationRunner {
    private final ScenarioBootstrapService service;
    private final String date;
    private final String anchor;

    public ScenarioBootstrap(
            ScenarioBootstrapService service,
            @Value("${routeroad.bootstrap.scenario.service-date:}") String date,
            @Value("${routeroad.bootstrap.scenario.model-anchor-at:}") String anchor) {
        this.service = service;
        this.date = date;
        this.anchor = anchor;
    }

    @Override
    public void run(ApplicationArguments args) {
        service.initialize(LocalDate.parse(date), Instant.parse(anchor));
    }
}
