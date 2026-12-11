package com.routeroad.planning.config;

import com.routeroad.auth.infrastructure.security.JsonSecurityErrors;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.*;
import org.springframework.core.annotation.Order;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.context.NullSecurityContextRepository;
import org.springframework.security.web.context.SecurityContextHolderFilter;
import org.springframework.web.filter.OncePerRequestFilter;

/** Пользовательские CSRF/Origin не меняются. Callback использует отдельный секрет и никогда не сессию. */
@Configuration(proxyBeanMethods = false)
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class PlanningCallbackSecurity {
    @Bean
    @Order(1)
    SecurityFilterChain planningCallbackChain(
            HttpSecurity http,
            JsonSecurityErrors errors,
            @Value("${routeroad.planning.callback-token:}") String secret)
            throws Exception {
        var authentication =
                new OncePerRequestFilter() {
                    @Override
                    protected void doFilterInternal(
                            HttpServletRequest request,
                            HttpServletResponse response,
                            FilterChain chain)
                            throws ServletException, IOException {
                        String supplied = request.getHeader("Authorization");
                        if (secret.length() < 32
                                || supplied == null
                                || !MessageDigest.isEqual(
                                        ("Bearer " + secret).getBytes(StandardCharsets.UTF_8),
                                        supplied.getBytes(StandardCharsets.UTF_8))) {
                            errors.write(
                                    response,
                                    401,
                                    "UNAUTHENTICATED",
                                    "Требуется межсервисная авторизация");
                            return;
                        }
                        chain.doFilter(request, response);
                    }
                };
        return http.securityMatcher("/plans/ready")
                .securityContext(
                        c -> c.securityContextRepository(new NullSecurityContextRepository()))
                .sessionManagement(c -> c.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .requestCache(AbstractHttpConfigurer::disable)
                .formLogin(AbstractHttpConfigurer::disable)
                .httpBasic(AbstractHttpConfigurer::disable)
                .logout(AbstractHttpConfigurer::disable)
                .csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(c -> c.anyRequest().permitAll())
                .addFilterAfter(authentication, SecurityContextHolderFilter.class)
                .build();
    }
}
