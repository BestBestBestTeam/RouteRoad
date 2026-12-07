package com.routeroad.shared.config;

import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
public class RealClockConfiguration {
    @Bean
    Clock realClock() {
        return Clock.systemUTC();
    }
}
