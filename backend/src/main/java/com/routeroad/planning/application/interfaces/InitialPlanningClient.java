package com.routeroad.planning.application.interfaces;

import java.util.UUID;

/** Вычисление и запись неактивного плана принадлежат Python; Java только проверяет и активирует. */
public interface InitialPlanningClient {
    AssignResponse assign(AssignRequest request, UUID scenarioId, UUID executionToken);
}
