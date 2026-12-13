package com.laioffer.onlineorder.controller;




import com.laioffer.onlineorder.entity.MenuItemEntity;
import com.laioffer.onlineorder.model.RestaurantDto;
import com.laioffer.onlineorder.service.MenuItemService;
import com.laioffer.onlineorder.service.RestaurantService;
import com.laioffer.onlineorder.service.AnalyticsEventService;
import com.laioffer.onlineorder.service.CustomerService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.userdetails.User;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;


import java.util.List;


@RestController
public class MenuController {


    private final RestaurantService restaurantService;
    private final MenuItemService menuItemService;
    private final AnalyticsEventService analyticsEvents;
    private final CustomerService customerService;


    public MenuController(RestaurantService restaurantService, MenuItemService menuItemService,
            AnalyticsEventService analyticsEvents, CustomerService customerService) {
        this.restaurantService = restaurantService;
        this.menuItemService = menuItemService;
        this.analyticsEvents = analyticsEvents;
        this.customerService = customerService;
    }


    @GetMapping("/restaurant/{restaurantId}/menu")
    public List<MenuItemEntity> getMenuByRestaurant(@PathVariable("restaurantId") long restaurantId,
            @AuthenticationPrincipal User user, HttpServletRequest request) {
        List<MenuItemEntity> result = menuItemService.getMenuItemsByRestaurantId(restaurantId);
        if (user != null) analyticsEvents.recordBestEffort(
                customerService.getCustomerByEmail(user.getUsername()).id(), request.getSession().getId(), "view_menu");
        return result;
    }


    @GetMapping("/restaurants/menu")
    public List<RestaurantDto> getMenuForAllRestaurants() {
        return restaurantService.getRestaurants();
    }
}

