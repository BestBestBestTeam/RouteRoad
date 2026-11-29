package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.PlanningRunEntity;
import org.springframework.data.repository.Repository;

import java.util.Optional;
import java.util.UUID;

/** Reads runs persisted by Python without exposing save or delete methods. */
public interface PlanningRunRepository extends Repository<PlanningRunEntity, Long> {

    Optional<PlanningRunEntity> findById(Long planVersion);

    Optional<PlanningRunEntity> findByRequestId(UUID requestId);
}
