// Register Service Worker
if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/static/js/sw.js')
        .then(() => console.log('SW registered'))
        .catch(err => console.log('SW error:', err));
}

// Capture GPS coordinates
function getLocation() {
    return new Promise((resolve) => {
        if (navigator.geolocation) {
            navigator.geolocation.getCurrentPosition(
                pos => resolve({lat: pos.coords.latitude, lng: pos.coords.longitude}),
                err => resolve({lat: 0, lng: 0})
            );
        } else {
            resolve({lat: 0, lng: 0});
        }
    });
}

// Submit order via AJAX
const orderForm = document.getElementById("orderForm");
if(orderForm){
    orderForm.addEventListener("submit", async e => {
        e.preventDefault();
        const gps = await getLocation();
        document.getElementById("latitude").value = gps.lat;
        document.getElementById("longitude").value = gps.lng;

        const formData = new FormData(orderForm);
        const data = {};
        formData.forEach((value,key) => data[key] = value);

        fetch("/submit_order", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(data)
        })
        .then(res => res.json())
        .then(res => {
            document.getElementById("result").innerText = res.message;
            // Trigger notification if supported
            if(Notification.permission === "granted"){
                new Notification("New Order Placed", {body: res.message});
            }
        });
    });
}

// Ask permission for notifications
if(Notification.permission !== "granted"){
    Notification.requestPermission();
}