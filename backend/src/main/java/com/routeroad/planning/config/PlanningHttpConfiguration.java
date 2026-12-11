package com.routeroad.planning.config;

import com.routeroad.planning.infrastructure.client.HttpInitialPlanningClient;
import java.net.URI;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.*;
import tools.jackson.databind.json.JsonMapper;

@Configuration(proxyBeanMethods = false)
@Profile("!context-smoke")
@ConditionalOnProperty(name = "routeroad.planning.enabled", havingValue = "true")
public class PlanningHttpConfiguration {
    @Bean(destroyMethod = "close")
    HttpInitialPlanningClient initialPlanningClient(
            @Value("${routeroad.planning.base-url:http://127.0.0.1:8000}") URI baseUrl,
            @Value("${routeroad.planning.connect-timeout:PT3S}") Duration connectTimeout,
            @Value("${routeroad.planning.read-timeout:PT60S}") Duration readTimeout,
            JsonMapper json) {
        return new HttpInitialPlanningClient(baseUrl, connectTimeout, readTimeout, json);
    }
}
