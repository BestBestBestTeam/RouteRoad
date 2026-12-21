package com.routeroad.planning.application.service;

import com.routeroad.planning.infrastructure.repository.PlanningRunRepository;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.ApiCommandStatus;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

/** Callback и HTTP-ответ применяются одним BusinessCommandService.apply, token погашается при commit. */
@Service
@Profile("!context-smoke")
public class PlanningReadyService {
    private final PlanningRunRepository runs;
    private final StoredPlanReader saved;
    private final CommandStore store;
    private final CommandDocuments documents;
    private final BusinessCommandService commands;

    public PlanningReadyService(
            PlanningRunRepository runs,
            StoredPlanReader saved,
            CommandStore store,
            CommandDocuments documents,
            BusinessCommandService commands) {
        this.runs = runs;
        this.saved = saved;
        this.store = store;
        this.documents = documents;
        this.commands = commands;
    }

    public void ready(long planVersion, UUID scenarioId, UUID token) {
        var run = runs.findById(planVersion).orElseThrow(PlanningReadyService::notFound);
        var command =
                store.findPlanningRequest(run.getRequestId())
                        .orElseThrow(PlanningReadyService::notFound);
        if (!command.scenarioId().equals(scenarioId)) {
            throw new CommandException(409, "SCENARIO_RESET", "Поколение расчёта не совпадает");
        }
        var execution = documents.section(command.request(), "execution");
        if (command.status() == ApiCommandStatus.SUCCEEDED
                && token.toString().equals(execution.get("completed_token"))
                && command.result()
                        .path("plan_version")
                        .asString()
                        .equals(Long.toString(planVersion))) {
            return;
        }
        if (command.status() != ApiCommandStatus.RUNNING
                || !token.toString().equals(execution.get("token"))) {
            throw stale();
        }
        var response = saved.find(run.getRequestId()).orElseThrow(PlanningReadyService::notFound);
        var lease = new BusinessCommandService.Lease(command, token);
        try {
            if (!commands.apply(lease, response)) {
                // Повтор мог прийти одновременно с успешным HTTP-ответом.
                var latest = store.find(command.id()).orElseThrow();
                if (latest.status() == ApiCommandStatus.SUCCEEDED
                        && latest.result()
                                .path("plan_version")
                                .asString()
                                .equals(Long.toString(planVersion))
                        && token.toString()
                                .equals(
                                        documents
                                                .section(latest.request(), "execution")
                                                .get("completed_token"))) {
                    return;
                }
                throw stale();
            }
        } catch (CommandException invalid) {
            commands.fail(lease, invalid);
            throw invalid;
        }
    }

    private static CommandException notFound() {
        return new CommandException(404, "NOT_FOUND", "Расчёт не найден");
    }

    private static CommandException stale() {
        return new CommandException(409, "CONFLICT", "Попытка расчёта больше не действует");
    }
}
