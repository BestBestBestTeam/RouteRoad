package com.routeroad;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest
@ActiveProfiles("context-smoke")
class RouteRoadApplicationTests {
    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.simulation.application.interfaces.ScenarioMutationGuard mutationGuard;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.execution.application.reader.HistoryReader historyReader;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.execution.application.reader.AlertReader alertReader;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.workday.application.reader.WorkdayMapReader mapReader;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.couriers.application.reader.CourierScheduleReader scheduleReader;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.execution.application.reader.OrderAlerts orderAlerts;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.orders.application.reader.OrderReader orderReader;

    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.workday.application.reader.WorkdayReader workdayReader;


    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.shared.infrastructure.repository.AppUserRepository users;
    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.couriers.infrastructure.repository.CourierRepository couriers;
    @org.springframework.test.context.bean.override.mockito.MockitoBean
    com.routeroad.simulation.infrastructure.repository.ScenarioStateRepository scenarios;


	@Test
	void contextLoads() {
	}

}
