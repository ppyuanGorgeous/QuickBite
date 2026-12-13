package com.laioffer.onlineorder.controller;




import com.laioffer.onlineorder.entity.CustomerEntity;
import com.laioffer.onlineorder.model.AddToCartBody;
import com.laioffer.onlineorder.model.CartDto;
import com.laioffer.onlineorder.service.CartService;
import com.laioffer.onlineorder.service.CustomerService;
import com.laioffer.onlineorder.service.CheckoutService;
import com.laioffer.onlineorder.service.AnalyticsEventService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.userdetails.User;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;


@RestController
public class CartController {


    private final CartService cartService;
    private final CustomerService customerService;
    private final CheckoutService checkoutService;
    private final AnalyticsEventService analyticsEvents;


    public CartController(
            CartService cartService,
            CustomerService customerService,
            CheckoutService checkoutService,
            AnalyticsEventService analyticsEvents
    ) {
        this.cartService = cartService;
        this.customerService = customerService;
        this.checkoutService = checkoutService;
        this.analyticsEvents = analyticsEvents;
    }


    @GetMapping("/cart")
    public CartDto getCart(@AuthenticationPrincipal User user) {
        CustomerEntity customer = customerService.getCustomerByEmail(user.getUsername());
        return cartService.getCart(customer.id());
    }


    @PostMapping("/cart")
    public void addToCart(@AuthenticationPrincipal User user, @RequestBody AddToCartBody body, HttpServletRequest request) {
        CustomerEntity customer = customerService.getCustomerByEmail(user.getUsername());
        cartService.addMenuItemToCart(customer.id(), body.menuId());
        analyticsEvents.recordBestEffort(customer.id(), request.getSession().getId(), "add_to_cart");
    }


    @PostMapping("/cart/checkout")
    public void checkout(@AuthenticationPrincipal User user, HttpServletRequest request) {
        CustomerEntity customer = customerService.getCustomerByEmail(user.getUsername());
        String sessionId = request.getSession().getId();
        analyticsEvents.recordBestEffort(customer.id(), sessionId, "checkout_started");
        checkoutService.checkout(customer.id(), sessionId);
    }
}
