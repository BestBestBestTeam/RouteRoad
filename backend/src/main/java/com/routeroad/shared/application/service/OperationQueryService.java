package com.routeroad.shared.application.service;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.shared.api.dto.OperationView;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.simulation.application.service.ScenarioClockQuery;
import java.util.Locale;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;

@Service
@Profile("!context-smoke")
public class OperationQueryService {
    private final CommandStore commands;
    private final AccountService accounts;
    private final ScenarioClockQuery scenario;
    private final BusinessCommandService execution;

    public OperationQueryService(
            CommandStore commands,
            AccountService accounts,
            ScenarioClockQuery scenario,
            BusinessCommandService execution) {
        this.commands = commands;
        this.accounts = accounts;
        this.scenario = scenario;
        this.execution = execution;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public OperationView get(UUID id, String login) {
        var viewer = accounts.current(login);
        var c =
                commands.find(id)
                        .orElseThrow(
                                () ->
                                        new CommandException(
                                                404, "NOT_FOUND", "Операция не найдена"));
        if (viewer.role() != AppUserRole.DISPATCHER && !viewer.id().equals(c.actorId())) {
            throw new CommandException(404, "NOT_FOUND", "Операция не найдена");
        }
        var context = scenario.get(null);
        var clock =
                context.filter(v -> v.clock().scenarioId().equals(c.scenarioId()))
                        .map(ScenarioClockQuery.Context::clock)
                        .orElseGet(() -> execution.savedClock(c));
        if (c.type().equals("SCENARIO_RESET")
                && c.status() == com.routeroad.shared.domain.ApiCommandStatus.SUCCEEDED) {
            clock = execution.savedClock(c);
        }
        if (clock == null) {
            throw new CommandException(
                    409, "SCENARIO_NOT_INITIALIZED", "Снимок сценария недоступен");
        }
        return new OperationView(
                c.id(), c.status().name().toLowerCase(Locale.ROOT), c.result(), c.error(), clock);
    }
}
