package com.routeroad.auth.application;

import com.routeroad.shared.domain.AppUserRole;
import java.util.UUID;

/** Публичные данные аккаунта. Учётные данные остаются внутри этого слоя приложения. */
public record Account(
        UUID id, String login, String name, AppUserRole role, UUID courierId, boolean enabled) {
    public Account(UUID id, String login, String name, AppUserRole role, UUID courierId) {
        this(id, login, name, role, courierId, true);
    }
}
