package com.routeroad.shared.infrastructure.repository;

import com.routeroad.shared.infrastructure.entity.ApiCommandEntity;
import org.jspecify.annotations.Nullable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;
import java.util.UUID;

public interface ApiCommandRepository extends JpaRepository<ApiCommandEntity, UUID> {

    Optional<ApiCommandEntity> findByActorIdAndIdempotencyKey(@Nullable UUID actorId, UUID idempotencyKey);
}
