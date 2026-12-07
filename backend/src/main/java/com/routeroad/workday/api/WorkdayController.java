package com.routeroad.workday.api;

import com.routeroad.auth.api.dto.ApiError;
import com.routeroad.simulation.application.exception.ScenarioNotInitializedException;
import com.routeroad.workday.api.dto.MapView;
import com.routeroad.workday.api.dto.WorkdayView;
import com.routeroad.workday.application.service.WorkdayMapService;
import com.routeroad.workday.application.service.WorkdayService;
import java.time.format.DateTimeParseException;
import org.jspecify.annotations.Nullable;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class WorkdayController {
    private final WorkdayService service;

    private final WorkdayMapService map;

    public WorkdayController(WorkdayService service, WorkdayMapService map) {
        this.service = service;
        this.map = map;
    }

    @GetMapping("/api/workday")
    public WorkdayView get(@RequestParam(required = false) @Nullable String date) {
        return service.get(com.routeroad.shared.api.mapper.QueryParameters.date(date));
    }

    @GetMapping("/api/workday/map")
    public MapView map(@RequestParam(required = false) @Nullable String date) {
        return map.get(com.routeroad.shared.api.mapper.QueryParameters.date(date));
    }

    @ExceptionHandler({DateTimeParseException.class, IllegalArgumentException.class})
    ResponseEntity<ApiError> invalidDate() {
        return ResponseEntity.badRequest()
                .body(ApiError.of("INVALID_REQUEST", "Ожидается корректная дата YYYY-MM-DD"));
    }

    @ExceptionHandler(ScenarioNotInitializedException.class)
    ResponseEntity<ApiError> missingScenario() {
        return ResponseEntity.status(409)
                .body(ApiError.of("SCENARIO_NOT_INITIALIZED", "Сценарий ещё не подготовлен"));
    }
}
