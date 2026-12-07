package com.routeroad.workday.application.service;

import com.routeroad.simulation.application.exception.ScenarioNotInitializedException;
import com.routeroad.simulation.application.service.ScenarioClockQuery;
import com.routeroad.workday.api.dto.MapView;
import com.routeroad.workday.application.reader.WorkdayMapReader;
import java.time.LocalDate;
import org.jspecify.annotations.Nullable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Service
public class WorkdayMapService {
    private final WorkdayMapReader reader;
    private final ScenarioClockQuery scenario;

    public WorkdayMapService(WorkdayMapReader reader, ScenarioClockQuery scenario) {
        this.reader = reader;
        this.scenario = scenario;
    }

    // Чтобы карта была согласованной, читаем часы, маршруты, остановки и заявки из одного снимка
    // PostgreSQL.
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public MapView get(@Nullable LocalDate date) {
        var context = scenario.get(date).orElseThrow(ScenarioNotInitializedException::new);
        var data = reader.read(context.date());
        return new MapView(
                data.orders(),
                data.couriers(),
                data.offices(),
                data.routes(),
                data.alerts(),
                context.clock());
    }
}
