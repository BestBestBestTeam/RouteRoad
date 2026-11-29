package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.PlanningRunEntity;
import org.springframework.data.repository.Repository;

import java.util.Optional;
import java.util.UUID;

/** Читает запуски расчёта, сохранённые Python. Операций сохранения и удаления в репозитории нет. */
public interface PlanningRunRepository extends Repository<PlanningRunEntity, Long> {

    Optional<PlanningRunEntity> findById(Long planVersion);

    Optional<PlanningRunEntity> findByRequestId(UUID requestId);
}
