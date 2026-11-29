package com.routeroad.simulation.application.exception;

public class ScenarioNotInitializedException extends RuntimeException {
    public ScenarioNotInitializedException() {
        super("Сценарий ещё не подготовлен");
    }
}
