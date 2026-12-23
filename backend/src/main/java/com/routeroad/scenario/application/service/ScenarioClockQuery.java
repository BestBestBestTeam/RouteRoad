package com.routeroad.scenario.application.service;

import com.routeroad.scenario.application.reader.ScenarioReader;
import com.routeroad.shared.api.dto.Clock;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
import java.time.LocalDate;
import java.util.Map;
import java.util.Optional;
import org.springframework.stereotype.Component;

/**
 * Прибавляет к опорному модельному времени реальное прошедшее время с учётом скорости сценария. При
 * нулевой скорости время остаётся опорным. В рамках транзакции используется один снимок часов,
 * чтобы отметки в ответе и проверка сроков опирались на один модельный момент.
 */
@Component
public class ScenarioClockQuery {
    private final ScenarioReader reader;
    private final java.time.Clock realClock;

    public ScenarioClockQuery(ScenarioReader reader, java.time.Clock realClock) {
        this.reader = reader;
        this.realClock = realClock;
    }

    public record Context(
            LocalDate date, LocalDate scenarioDate, Clock clock, Map<String, Object> config) {}

    public Optional<Context> get(LocalDate requestedDate) {
        return getAt(requestedDate, realClock.instant());
    }

    /** Смена скорости использует один реальный момент для вычисления времени и обоих якорей. */
    public Optional<Context> getAt(LocalDate requestedDate, java.time.Instant realAt) {
        return reader.findCurrent()
                .map(
                        state -> {
                            var elapsed = Duration.between(state.realAnchorAt(), realAt);
                            var seconds =
                                    BigDecimal.valueOf(elapsed.getSeconds())
                                            .add(BigDecimal.valueOf(elapsed.getNano(), 9));
                            var scaled =
                                    seconds.multiply(BigDecimal.valueOf(state.speed()))
                                            .setScale(9, RoundingMode.DOWN);
                            var now =
                                    state.modelAnchorAt()
                                            .plusSeconds(scaled.toBigInteger().longValueExact())
                                            .plusNanos(
                                                    scaled.remainder(BigDecimal.ONE)
                                                            .movePointRight(9)
                                                            .longValueExact());
                            return new Context(
                                    requestedDate == null ? state.serviceDate() : requestedDate,
                                    state.serviceDate(),
                                    new Clock(state.id(), now, state.speed(), state.revision()),
                                    state.config());
                        });
    }
}
