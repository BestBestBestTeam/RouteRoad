package com.routeroad.offices.infrastructure.repository;

import com.routeroad.offices.infrastructure.entity.OfficeEntity;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface OfficeRepository extends JpaRepository<OfficeEntity, UUID> {}
