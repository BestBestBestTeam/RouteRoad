package com.routeroad.auth.infrastructure.repository;

import com.routeroad.auth.application.Account;
import com.routeroad.auth.application.exception.AccountException;
import com.routeroad.auth.application.interfaces.AccountStore;
import com.routeroad.couriers.infrastructure.repository.CourierRepository;
import com.routeroad.scenario.infrastructure.repository.ScenarioStateRepository;
import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.shared.infrastructure.entity.AppUserEntity;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.util.Optional;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Component;

@Component
public class JpaAccountStore implements AccountStore {
    private final AppUserRepository users;
    private final CourierRepository couriers;
    private final ScenarioStateRepository scenarios;
    private final com.routeroad.scenario.application.interfaces.ScenarioMutationGuard guard;

    public JpaAccountStore(
            AppUserRepository users,
            CourierRepository couriers,
            ScenarioStateRepository scenarios,
            com.routeroad.scenario.application.interfaces.ScenarioMutationGuard guard) {
        this.users = users;
        this.couriers = couriers;
        this.scenarios = scenarios;
        this.guard = guard;
    }

    @Override
    public Optional<Account> findByLogin(String login) {
        return users.findByLogin(login).map(this::view);
    }

    @Override
    public boolean loginExists(String login) {
        return users.existsByLogin(login);
    }

    @Override
    public boolean courierAccountExists(UUID id) {
        return users.existsByCourierId(id);
    }

    @Override
    public boolean courierExists(UUID id) {
        return couriers.existsById(id);
    }

    @Override
    public boolean lockCurrentScenario(UUID id) {
        guard.lock();
        return scenarios.findByScenarioId(id).isPresent();
    }

    @Override
    public Account rename(String login, String name) {
        guard.lock();
        var user =
                users.findByLogin(login)
                        .orElseThrow(
                                () ->
                                        new AccountException(
                                                AccountException.Kind.UNAUTHENTICATED,
                                                "Требуется вход в систему"));
        if (!user.isEnabled()) {
            throw new AccountException(
                    AccountException.Kind.UNAUTHENTICATED, "Требуется вход в систему");
        }
        user.rename(name);
        renameLinkedCourier(user.getCourierId(), name);
        return view(user);
    }

    @Override
    public Account create(
            String login, String passwordHash, String name, AppUserRole role, UUID courierId) {
        try {
            var user =
                    users.saveAndFlush(
                            new AppUserEntity(
                                    UUID.randomUUID(), login, passwordHash, name, role, courierId));
            renameLinkedCourier(courierId, name);
            return view(user);
        } catch (DataIntegrityViolationException exception) {
            // Конфликтом регистрации считаются нарушения только двух ограничений уникальности
            // аккаунта.
            Throwable cause = exception;
            while (cause != null) {
                if (cause instanceof org.hibernate.exception.ConstraintViolationException violation
                        && ("app_user_login_key".equals(violation.getConstraintName())
                                || "app_user_courier_key".equals(violation.getConstraintName()))) {
                    throw new AccountException(
                            AccountException.Kind.CONFLICT,
                            "Логин или представитель уже связан с аккаунтом");
                }
                cause = cause.getCause();
            }
            throw exception;
        }
    }

    private void renameLinkedCourier(UUID courierId, String name) {
        if (courierId == null) {
            return;
        }

        var courier =
                couriers.findById(courierId)
                        .orElseThrow(
                                () ->
                                        new AccountException(
                                                AccountException.Kind.NOT_FOUND,
                                                "Представитель не найден"));
        courier.rename(name);
    }

    private Account view(AppUserEntity user) {
        return new Account(
                user.getId(),
                user.getLogin(),
                user.getName(),
                user.getRole(),
                user.getCourierId(),
                user.isEnabled());
    }
}
