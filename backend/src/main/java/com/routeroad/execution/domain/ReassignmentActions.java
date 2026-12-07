package com.routeroad.execution.domain;

import java.time.Instant;
import java.util.List;

/** Вычисляет доступные действия при чтении. Когда команды будут реализованы, они должны проверять эти ограничения самостоятельно. */
public final class ReassignmentActions {
    private ReassignmentActions() {}

    /** Использует модельное время, поэтому пауза симуляции приостанавливает и отсчёт срока ручного переназначения. */
    public static boolean manualAllowed(Instant modelNow, Instant deadline) {
        return deadline != null && modelNow.isBefore(deadline);
    }

    /** По истечении срока ручное переназначение закрывается. Подходящие заявки всё ещё можно переназначить автоматически. */
    public static List<String> forAlert(boolean eligible, Instant modelNow, Instant deadline) {
        if (!eligible) {
            return List.of();
        }
        return manualAllowed(modelNow, deadline)
                ? List.of("REASSIGN", "AUTO_REASSIGN")
                : List.of("AUTO_REASSIGN");
    }
}
