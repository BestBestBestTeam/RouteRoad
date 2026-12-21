package com.routeroad.scenario.application.service;

import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.scenario.api.dto.ScenarioResetResult;
import com.routeroad.scenario.application.interfaces.ScenarioWriter;
import com.routeroad.scenario.application.reader.ScenarioReader;
import com.routeroad.scenario.config.DemoSettings;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.interfaces.CommandHandler;
import com.routeroad.shared.application.service.CommandInvalidationService;
import com.routeroad.shared.domain.*;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("!context-smoke")
public class ScenarioResetOperation implements CommandHandler {
    private final ScenarioWriter writer;
    private final ScenarioReader states;
    private final ScenarioClockQuery clock;
    private final CommandInvalidationService invalidation;
    private final DemoSettings settings;
    private final CommandDocuments documents;
    private final BusinessEventWriter events;
    private final java.time.Clock realClock;

    public ScenarioResetOperation(
            ScenarioWriter writer,
            ScenarioReader states,
            ScenarioClockQuery clock,
            CommandInvalidationService invalidation,
            DemoSettings settings,
            CommandDocuments documents,
            BusinessEventWriter events,
            java.time.Clock realClock) {
        this.writer = writer;
        this.states = states;
        this.clock = clock;
        this.invalidation = invalidation;
        this.settings = settings;
        this.documents = documents;
        this.events = events;
        this.realClock = realClock;
    }

    @Override
    public String type() {
        return "SCENARIO_RESET";
    }

    @Override
    public Map<String, Object> resolve(LogicalCommand input, Clock current, Actor actor) {
        settings.requireEnabled();
        return Map.of();
    }

    @Override
    public Object compute(CommandRecord command) {
        return null;
    }

    @Override
    public Completion apply(CommandRecord command, Object computed, Actor actor, Clock oldClock) {
        settings.requireEnabled();
        var state = states.findCurrent().orElseThrow();
        if (!state.id().equals(command.scenarioId())) {
            throw new IllegalStateException("Unexpected generation");
        }

        invalidation.invalidate(state.id(), command.id(), oldClock);
        writer.clearSubjectData(state.id());
        UUID generation = UUID.randomUUID();
        writer.replaceEmpty(
                state.id(),
                generation,
                state.serviceDate(),
                oldClock.now(),
                realClock.instant(),
                Math.addExact(oldClock.revision(), 1));

        var resetClock = clock.get(null).orElseThrow().clock();
        events.append(
                BusinessEventType.SCENARIO_RESET,
                state.serviceDate(),
                null,
                null,
                actor,
                resetClock.now(),
                resetClock,
                "Сценарий сброшен",
                Map.of(
                        "command_id",
                        command.id(),
                        "from_scenario_id",
                        state.id(),
                        "to_scenario_id",
                        generation));
        return new Completion(documents.tree(new ScenarioResetResult(generation)), resetClock);
    }
}
