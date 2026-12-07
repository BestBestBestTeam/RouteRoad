package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.AssignmentEntity;
import com.routeroad.planning.infrastructure.entity.AssignmentId;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.repository.Repository;

/** Читает сохранённые Python решения по назначениям. Операций записи в репозитории нет. */
public interface AssignmentRepository extends Repository<AssignmentEntity, AssignmentId> {

    Optional<AssignmentEntity> findById(AssignmentId id);

    Page<AssignmentEntity> findById_OrderIdOrderById_PlanVersionDesc(
            UUID orderId, Pageable pageable);

    List<AssignmentEntity> findById_PlanVersion(Long planVersion);
}
