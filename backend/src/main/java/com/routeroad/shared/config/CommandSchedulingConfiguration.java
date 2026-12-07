package com.routeroad.shared.config;

import org.springframework.context.annotation.*;
import org.springframework.scheduling.annotation.EnableScheduling;

@Configuration(proxyBeanMethods = false)
@Profile("!context-smoke")
@EnableScheduling
public class CommandSchedulingConfiguration {}
