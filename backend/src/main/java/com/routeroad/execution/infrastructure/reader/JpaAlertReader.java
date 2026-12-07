package com.routeroad.execution.infrastructure.reader;

import com.routeroad.execution.api.dto.AlertView;
import com.routeroad.execution.application.reader.AlertReader;
import com.routeroad.execution.infrastructure.mapper.AlertViewAssembler;
import com.routeroad.execution.infrastructure.repository.AlertRepository;
import java.time.Instant;
import java.util.*;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.stereotype.Component;

/**
 * Подсчитывает подходящие заголовки алертов и выбирает их страницу до пакетной загрузки всех
 * элементов. Размер группы не влияет на общее количество и границы страниц.
 */
@Component
public class JpaAlertReader implements AlertReader {
    private final AlertRepository alerts;
    private final AlertViewAssembler assembler;

    public JpaAlertReader(AlertRepository alerts, AlertViewAssembler assembler) {
        this.alerts = alerts;
        this.assembler = assembler;
    }

    @Override
    public Result find(
            Filter filter,
            int limit,
            long offset,
            boolean allowDispatcherActions,
            Instant modelNow) {
        String status = filter.status() == null ? null : filter.status().name();
        String severity = filter.severity() == null ? null : filter.severity().name();
        long total = alerts.countAlertList(filter.date(), filter.search(), status, severity);
        if (total == 0) {
            return new Result(List.of(), 0);
        }
        var ids =
                alerts.findAlertPageIds(
                        filter.date(), filter.search(), status, severity, limit, offset);
        if (ids.isEmpty()) {
            return new Result(List.of(), total);
        }
        var views =
                assembler
                        .assemble(
                                alerts.findViewsByIds(ids, filter.date()),
                                allowDispatcherActions,
                                modelNow)
                        .stream()
                        .collect(Collectors.toMap(AlertView::id, Function.identity()));
        // Порядок строк из запроса элементов может отличаться от заданного порядка заголовков на
        // странице.
        return new Result(
                ids.stream().map(id -> Objects.requireNonNull(views.get(id))).toList(), total);
    }
}
