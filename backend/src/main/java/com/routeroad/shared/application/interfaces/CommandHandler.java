package com.routeroad.shared.application.interfaces;

import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.domain.CommandRecord;
import com.routeroad.shared.domain.LogicalCommand;
import java.util.Map;
import tools.jackson.databind.JsonNode;

/** Только compute вызывается вне транзакции; resolve/apply выполняются под сценарным барьером. */
public interface CommandHandler {
    String type();

    default void authorize(Actor actor) {
        if (actor.role() == Actor.Role.REPRESENTATIVE) {
            throw new com.routeroad.shared.application.exception.CommandException(
                    403, "FORBIDDEN", "Недостаточно прав");
        }
    }

    Map<String, Object> resolve(LogicalCommand command, Clock clock, Actor actor);

    Object compute(CommandRecord command);

    Completion apply(CommandRecord command, Object computed, Actor actor, Clock clock);

    /** Только явный бизнес-конфликт может заменить снимок; технический retry сохраняет resolved. */
    default java.util.Optional<Map<String, Object>> refreshAfterConflict(
            CommandRecord command,
            com.routeroad.shared.application.exception.CommandException error,
            Clock clock) {
        return java.util.Optional.empty();
    }

    record Completion(JsonNode result, Clock clock) {}
}
