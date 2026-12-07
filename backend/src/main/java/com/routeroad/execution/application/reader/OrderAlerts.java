package com.routeroad.execution.application.reader;

import com.routeroad.execution.api.dto.AlertView;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;

public interface OrderAlerts {
    /** Пустой идентификатор представителя означает доступ диспетчера. Представителю видны только его алерты по отдельным заявкам. */
    List<AlertView> find(
            UUID orderId,
            LocalDate date,
            UUID courierId,
            boolean allowDispatcherActions,
            Instant modelNow);
}
