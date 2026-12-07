package com.routeroad.shared.application.service;

import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.domain.ApiCommandStatus;
import com.routeroad.simulation.application.interfaces.ScenarioMutationGuard;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;

@Service
@Profile("!context-smoke")
public class CommandInvalidationService {
    private final CommandStore commands;
    private final CommandDocuments documents;
    private final ScenarioMutationGuard guard;

    public CommandInvalidationService(
            CommandStore commands, CommandDocuments documents, ScenarioMutationGuard guard) {
        this.commands = commands;
        this.documents = documents;
        this.guard = guard;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void invalidate(UUID generation, UUID except, Clock oldClock) {
        guard.requireHeld();
        commands.archiveClocks(generation, oldClock);
        for (var c : commands.unfinished(generation)) {
            if (!c.id().equals(except)) {
                var execution = documents.section(c.request(), "execution");
                execution.remove("token");
                execution.remove("lease_until");
                execution.put("response_clock", documents.object(oldClock));
                commands.save(
                        c.change(
                                documents.execution(c.request(), execution),
                                ApiCommandStatus.FAILED,
                                null,
                                documents.error("SCENARIO_RESET", "Сценарий изменился"),
                                oldClock.now()));
            }
        }
    }
}
