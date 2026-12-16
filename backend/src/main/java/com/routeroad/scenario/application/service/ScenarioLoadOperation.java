package com.routeroad.scenario.application.service;

import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.scenario.api.dto.ScenarioLoadResult;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.application.reader.ScenarioReader;
import com.routeroad.scenario.config.DemoSettings;
import com.routeroad.shared.api.dto.*;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.interfaces.*;
import com.routeroad.shared.domain.*;
import java.security.SecureRandom;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.*;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("!context-smoke")
public class ScenarioLoadOperation implements CommandHandler {
    private final ObjectProvider<ScenarioGeneratorClient> generator;
    private final GeneratedScenarioValidator validator;
    private final ScenarioWriter writer;
    private final ScenarioReader states;
    private final ScenarioClockQuery clock;
    private final CommandStore commands;
    private final CommandDocuments documents;
    private final DemoSettings settings;
    private final BusinessEventWriter events;
    private final java.time.Clock realClock;
    private final DemoRepresentativeAccounts demoAccounts;
    private final SecureRandom seeds = new SecureRandom();

    public ScenarioLoadOperation(
            ObjectProvider<ScenarioGeneratorClient> generator,
            GeneratedScenarioValidator validator,
            ScenarioWriter writer,
            ScenarioReader states,
            ScenarioClockQuery clock,
            CommandStore commands,
            CommandDocuments documents,
            DemoSettings settings,
            BusinessEventWriter events,
            java.time.Clock realClock,
            DemoRepresentativeAccounts demoAccounts) {
        this.generator = generator;
        this.validator = validator;
        this.writer = writer;
        this.states = states;
        this.clock = clock;
        this.commands = commands;
        this.documents = documents;
        this.settings = settings;
        this.events = events;
        this.realClock = realClock;
        this.demoAccounts = demoAccounts;
    }

    @Override
    public String type() {
        return "SCENARIO_LOAD";
    }

    private void requireEmpty() {
        var state =
                states.findCurrent()
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                409, "SCENARIO_RESET", "Сценарий изменился"));
        // Сохранённый seed отличает загруженный день от пустого, даже если генератор вернул ноль
        // заявок.
        if (writer.loaded(state.id()) || writer.hasSubjectData()) {
            throw new CommandException(409, "CONFLICT", "Сценарий уже содержит данные");
        }
    }

    @Override
    public Map<String, Object> resolve(LogicalCommand input, Clock current, Actor actor) {
        settings.requireEnabled();
        requireEmpty();
        if (commands.unfinished(input.scenarioId(), type())) {
            throw new CommandException(409, "CONFLICT", "Загрузка уже выполняется");
        }
        if (generator.getIfAvailable() == null) {
            throw unavailable();
        }

        LocalDate date = LocalDate.parse(input.parameters().get("date").toString());
        Object seed = input.parameters().get("seed");
        int selected = seed == null ? seeds.nextInt() : ((Number) seed).intValue();
        var resolved = new LinkedHashMap<String, Object>();
        resolved.put("date", date.toString());
        resolved.put("seed", selected);
        resolved.put("config", settings.generatorConfig());
        resolved.put("model_start_at", settings.dayStart(date).toString());
        resolved.put("initial_algorithm", settings.initialAlgorithm());
        resolved.put("speed", settings.speed());
        resolved.put("zone", settings.zone().getId());
        return resolved;
    }

    private ScenarioGenerationRequest request(CommandRecord command) {
        var value = documents.section(command.request(), "resolved");
        var config = documents.object(value.get("config"));
        // В командах, принятых до разделения настроек, в config ещё мог храниться алгоритм
        // планирования.
        config.remove("algorithm");
        // Ранее принятые команды ещё не содержали источник координат генератора.
        config.putIfAbsent("point_source", ScenarioGeneratorConfig.DEFAULT_POINT_SOURCE);
        return new ScenarioGenerationRequest(
                LocalDate.parse(value.get("date").toString()),
                ((Number) value.get("seed")).intValue(),
                config);
    }

    @Override
    public Object compute(CommandRecord command) {
        var client = generator.getIfAvailable();
        if (client == null) {
            throw unavailable();
        }

        var request = request(command);
        var generated = client.generate(request);
        var resolved = documents.section(command.request(), "resolved");
        validator.validate(generated, request, ZoneId.of(resolved.get("zone").toString()));
        // Копируем проверенный ответ, чтобы он не изменился в ожидании транзакции.
        return documents.tree(generated);
    }

    @Override
    public Completion apply(CommandRecord command, Object computed, Actor actor, Clock current) {
        settings.requireEnabled();
        requireEmpty();
        var resolved = documents.section(command.request(), "resolved");
        var generated = documents.convert(computed, GeneratedScenario.class);
        validator.validate(generated, request(command), ZoneId.of(resolved.get("zone").toString()));
        String initialAlgorithm =
                resolved.getOrDefault(
                                "initial_algorithm",
                                documents
                                        .object(resolved.get("config"))
                                        .getOrDefault("algorithm", "greedy"))
                        .toString();
        writer.load(
                command.scenarioId(),
                generated,
                Instant.parse(resolved.get("model_start_at").toString()),
                realClock.instant(),
                ((Number) resolved.get("speed")).doubleValue(),
                initialAlgorithm);
        demoAccounts.create(command.scenarioId(), generated.couriers());

        var loaded = clock.get(null).orElseThrow().clock();
        int orderCount = generated.orders().size();
        int courierCount = generated.couriers().size();
        events.append(
                BusinessEventType.DATA_LOADED,
                generated.date(),
                null,
                null,
                actor,
                loaded.now(),
                loaded,
                "Сценарий загружен",
                Map.of(
                        "command_id",
                        command.id(),
                        "seed",
                        generated.seed(),
                        "orders_count",
                        orderCount,
                        "couriers_count",
                        courierCount));
        return new Completion(
                documents.tree(new ScenarioLoadResult(generated.seed(), orderCount, courierCount)),
                loaded);
    }

    private static CommandException unavailable() {
        return new CommandException(
                503, "GENERATOR_UNAVAILABLE", "Генератор сценария не подключён");
    }
}
