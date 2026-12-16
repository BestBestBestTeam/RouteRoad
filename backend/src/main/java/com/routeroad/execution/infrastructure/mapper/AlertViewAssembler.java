package com.routeroad.execution.infrastructure.mapper;

import com.routeroad.execution.api.dto.AlertView;
import com.routeroad.execution.domain.ReassignmentActions;
import com.routeroad.execution.infrastructure.projection.OrderAlertRow;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Resolution;
import java.time.Instant;
import java.util.*;
import org.springframework.stereotype.Component;

/**
 * Формирует одинаковое представление алерта для карточки заявки и списка диспетчера. После решения
 * одного элемента действия для группы остаются доступны, если есть другой ожидающий элемент,
 * подходящий для переназначения.
 */
@Component
public class AlertViewAssembler {
    @org.springframework.beans.factory.annotation.Value("${routeroad.reassignment.enabled:false}")
    private boolean manualEnabled = true;

    public List<AlertView> assemble(
            List<OrderAlertRow> rows, boolean allowActions, Instant modelNow) {
        var groups = new LinkedHashMap<UUID, List<OrderAlertRow>>();
        for (var row : rows) {
            groups.computeIfAbsent(row.getId(), ignored -> new ArrayList<>()).add(row);
        }
        return groups.values().stream().map(group -> view(group, allowActions, modelNow)).toList();
    }

    // У заголовка алерта и каждой заявки собственные статус и резолюция.
    private AlertView view(List<OrderAlertRow> rows, boolean allowActions, Instant modelNow) {
        var header = rows.getFirst();
        var entries =
                rows.stream()
                        .filter(row -> row.getOrderId() != null)
                        .map(
                                row ->
                                        new AlertView.OrderEntry(
                                                row.getOrderId(),
                                                row.getItemStatus().toLowerCase(Locale.ROOT),
                                                resolution(
                                                        row.getItemResolvedAt(),
                                                        row.getItemResolvedBy(),
                                                        row.getItemResolverName(),
                                                        row.getItemResolverRole(),
                                                        row.getItemResolutionReason())))
                        .toList();
        long pending = entries.stream().filter(entry -> entry.status().equals("pending")).count();
        boolean hasEligiblePending =
                allowActions
                        && manualEnabled
                        && header.getStatus().equals("OPEN")
                        && rows.stream()
                                .anyMatch(
                                        row ->
                                                row.getOrderId() != null
                                                        && "PENDING".equals(row.getItemStatus())
                                                        && row.getItemCanReassign());
        String title =
                switch (header.getKind()) {
                    case "DELAY" ->
                            header.getScope().equals("ORDER")
                                    ? "Задержка встречи"
                                    : "Задержка представителя";
                    case "REFUSAL" ->
                            header.getScope().equals("ORDER")
                                    ? "Отказ от заявки"
                                    : "Отказ от заявок на день";
                    case "CONFLICT" -> "Конфликт назначения";
                    default -> throw new IllegalStateException("Unknown alert kind");
                };
        return new AlertView(
                header.getId(),
                header.getSourceEventId(),
                header.getServiceDate(),
                header.getCourierId(),
                header.getKind().toLowerCase(Locale.ROOT),
                header.getScope().toLowerCase(Locale.ROOT),
                header.getSeverity().toLowerCase(Locale.ROOT),
                header.getStatus().toLowerCase(Locale.ROOT),
                header.getReasonCode(),
                header.getReasonText(),
                header.getCreatedAt(),
                header.getDeadlineAt(),
                header.getResolvedAt(),
                header.getResolvedBy(),
                header.getResolutionReason(),
                entries.stream().map(AlertView.OrderEntry::orderId).toList(),
                entries,
                title,
                List.of("Затронуто заявок: " + entries.size(), "Ожидают решения: " + pending),
                resolution(
                        header.getResolvedAt(),
                        header.getResolvedBy(),
                        header.getResolverName(),
                        header.getResolverRole(),
                        header.getResolutionReason()),
                ReassignmentActions.forAlert(hasEligiblePending, modelNow, header.getDeadlineAt()));
    }

    private Resolution resolution(Instant at, UUID by, String name, String role, String reason) {
        if (at == null) {
            return null;
        }
        Actor actor =
                by == null
                        ? new Actor(null, "Система", Actor.Role.SYSTEM)
                        : new Actor(by, name, Actor.Role.valueOf(role.toUpperCase(Locale.ROOT)));
        // Причина в источнике может отсутствовать. Пустая строка для отображения не добавляет
        // вымышленного объяснения.
        return new Resolution(at, actor, reason == null ? "" : reason);
    }
}
