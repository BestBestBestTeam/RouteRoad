package com.routeroad.shared.infrastructure.repository;

import com.routeroad.shared.infrastructure.entity.AppUserEntity;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface AppUserRepository extends JpaRepository<AppUserEntity, UUID> {

    Optional<AppUserEntity> findByLogin(String login);

    Optional<AppUserEntity> findByCourierId(UUID courierId);

    boolean existsByLogin(String login);

    boolean existsByCourierId(UUID courierId);
}
