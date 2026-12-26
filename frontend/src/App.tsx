import { FormEvent, useEffect, useState } from "react";

type ChatMessage = {
  role: "user" | "agent";
  text: string;
  tools?: { name: string; status: string }[];
  recommendations?: RestaurantRecommendation[];
  preview?: OrderPreview;
};
type Profile = { diet: string; allergens: string[]; city: string; budget: number };
type DishPreview = {
  id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  eta_minutes?: number;
};
type RestaurantRecommendation = {
  restaurant: {
    id: string;
    name: string;
    city: string;
    cuisine: string;
    rating: number;
    eta_minutes?: number;
  };
  dishes: DishPreview[];
};
type OrderPreview = {
  restaurant_name: string;
  items: { dish_id: string; name: string; quantity: number; unit_price: number; subtotal: number }[];
  subtotal: number;
  delivery_fee: number;
  total: number;
  eta_minutes: number;
  expires_in_minutes: number;
};

export default function App() {
  const [token, setToken] = useState(localStorage.getItem("twiggy-token") || "");
  const [profile, setProfile] = useState<Profile>({
    diet: "veg",
    allergens: [],
    city: "Bengaluru",
    budget: 500,
  });
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [cart, setCart] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [toolStatus, setToolStatus] = useState("");
  const [authMode, setAuthMode] = useState<"eval" | "login" | "register">("eval");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState("");

  useEffect(() => {
    if (token) {
      fetch("/api/profile", { headers: { Authorization: `Bearer ${token}` } })
        .then((response) => response.json())
        .then((data) => setProfile(data))
        .catch(() => undefined);
      refreshCart();
    }
  }, [token]);

  async function startSession(event: FormEvent) {
    event.preventDefault();
    setAuthError("");
    try {
      const path = authMode === "eval"
        ? "/api/eval/token"
        : authMode === "register"
          ? "/api/auth/register"
          : "/api/auth/login";
      const body = authMode === "eval"
        ? profile
        : authMode === "register"
          ? { ...profile, email, password }
          : { email, password };
      const response = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const responseText = await response.text();
      let data: { detail?: string; token?: string; access_token?: string } = {};
      if (responseText) {
        try {
          data = JSON.parse(responseText);
        } catch {
          if (!response.ok) {
            throw new Error(`The API returned an unreadable response (HTTP ${response.status}).`);
          }
          throw new Error("The API returned an invalid authentication response.");
        }
      }
      if (!response.ok) {
        throw new Error(
          data.detail ||
            `The API returned an empty response (HTTP ${response.status}). Make sure the backend is running on port 8000.`,
        );
      }
      const bearerToken = data.token || data.access_token;
      if (!bearerToken) throw new Error("The API response did not include an authentication token.");
      localStorage.setItem("twiggy-token", bearerToken);
      setToken(bearerToken);
    } catch (error) {
      setAuthError(
        error instanceof TypeError
          ? "Could not reach the Twiggy API. Start the backend on port 8000, then try again."
          : error instanceof Error
            ? error.message
            : "Could not authenticate.",
      );
    }
  }

  async function refreshCart() {
    if (!token) return;
    const response = await fetch("/api/cart", {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (response.ok) setCart(await response.json());
  }

  async function sendMessage(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    if (!text || !token || loading) return;
    setMessages((current) => [...current, { role: "user", text }]);
    setInput("");
    setLoading(true);
    setToolStatus("Thinking...");

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ message: text }),
      });
      if (!response.ok || !response.body) throw new Error("Chat request failed");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let agentText = "";
      let agentMessage: ChatMessage | null = null;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";
        for (const line of lines) {
          if (!line) continue;
          const event = JSON.parse(line);
          if (event.type === "tool") {
            setToolStatus(`${event.tool.name}: ${event.tool.status}`);
          }
          if (event.type === "message") {
            agentText = event.message.message || "";
            agentMessage = {
              role: "agent",
              text: agentText,
              tools: event.message.tool_calls || [],
              recommendations: event.message.recommendations,
              preview: event.message.preview,
            };
          }
          if (event.type === "error") agentText = event.message;
        }
      }
      if (agentText) {
        setMessages((current) => [
          ...current,
          agentMessage || { role: "agent", text: agentText },
        ]);
      }
      await refreshCart();
    } catch (error) {
      setMessages((current) => [
        ...current,
        { role: "agent", text: error instanceof Error ? error.message : "Could not reach Genie." },
      ]);
    } finally {
      setLoading(false);
      setToolStatus("");
    }
  }

  if (!token) {
    return (
      <main className="min-h-screen bg-[#f7f7f5] flex items-center justify-center p-6">
        <form onSubmit={startSession} className="w-full max-w-md rounded-3xl bg-white p-8 shadow-xl">
          <div className="mb-6">
            <p className="text-brand font-bold">TWIGGY GENIE</p>
            <h1 className="text-3xl font-bold mt-2">Choose how you'd like to eat</h1>
          </div>
          <div className="flex gap-2 mb-5">
            {(["eval", "login", "register"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => setAuthMode(mode)}
                className={`rounded-full px-3 py-1 text-sm ${authMode === mode ? "bg-ink text-white" : "bg-gray-100"}`}
              >
                {mode === "eval" ? "Quick demo" : mode === "login" ? "Log in" : "Sign up"}
              </button>
            ))}
          </div>
          {authMode !== "eval" && (
            <>
              <label className="block text-sm font-semibold mb-2">Email</label>
              <input
                className="w-full rounded-xl border px-4 py-3 mb-4"
                type="email"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
              <label className="block text-sm font-semibold mb-2">Password</label>
              <input
                className="w-full rounded-xl border px-4 py-3 mb-4"
                type="password"
                minLength={8}
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </>
          )}
          <label className="block text-sm font-semibold mb-2">City</label>
          <input
            className="w-full rounded-xl border px-4 py-3 mb-4"
            value={profile.city}
            onChange={(event) => setProfile({ ...profile, city: event.target.value })}
          />
          {authMode !== "login" && (
            <>
              <label className="block text-sm font-semibold mb-2">Default budget (₹)</label>
              <input
                className="w-full rounded-xl border px-4 py-3 mb-4"
                type="number"
                min="0"
                step="50"
                required
                value={profile.budget}
                onChange={(event) =>
                  setProfile({ ...profile, budget: event.currentTarget.valueAsNumber })
                }
              />
            </>
          )}
          <label className="block text-sm font-semibold mb-2">Diet</label>
          <select
            className="w-full rounded-xl border px-4 py-3 mb-4"
            value={profile.diet}
            onChange={(event) => setProfile({ ...profile, diet: event.target.value })}
          >
            <option value="veg">Vegetarian</option>
            <option value="jain">Jain</option>
            <option value="eggetarian">Eggetarian</option>
            <option value="nonveg">Non-vegetarian</option>
          </select>
          <label className="block text-sm font-semibold mb-2">Allergens</label>
          <input
            className="w-full rounded-xl border px-4 py-3 mb-6"
            placeholder="peanut, gluten"
            value={profile.allergens.join(", ")}
            onChange={(event) =>
              setProfile({
                ...profile,
                allergens: event.target.value.split(",").map((item) => item.trim()).filter(Boolean),
              })
            }
          />
          <button className="w-full rounded-xl bg-brand px-4 py-3 font-bold text-white" type="submit">
            {authMode === "eval" ? "Start ordering" : authMode === "login" ? "Log in" : "Create account"}
          </button>
          {authError && <p className="mt-3 text-sm text-red-600">{authError}</p>}
        </form>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f7f7f5] p-4 md:p-8">
      <div className="mx-auto max-w-6xl grid lg:grid-cols-[1fr_340px] gap-6">
        <section className="rounded-3xl bg-white shadow-sm border border-black/5 flex flex-col h-[calc(100vh-64px)] min-h-[600px]">
          <header className="px-6 py-5 border-b flex justify-between items-center">
            <div>
              <p className="text-xs font-bold text-brand">TWIGGY GENIE</p>
              <h1 className="text-xl font-bold">What would you like?</h1>
            </div>
            <button
              className="text-sm text-gray-500"
              onClick={() => {
                localStorage.removeItem("twiggy-token");
                setToken("");
              }}
            >
              Sign out
            </button>
          </header>
          <div className="flex-1 overflow-y-auto p-6 space-y-4">
            {messages.length === 0 && (
              <div className="rounded-2xl bg-orange-50 p-5">
                <p className="font-semibold">Try a conversation</p>
                <p className="text-sm text-gray-600 mt-1">“Find spicy vegetarian food under ₹300.”</p>
              </div>
            )}
            {messages.map((message, index) => (
              <div
                key={index}
                className={`max-w-[85%] rounded-2xl px-4 py-3 ${
                  message.role === "user"
                    ? "ml-auto bg-ink text-white"
                    : "mr-auto bg-gray-100"
                }`}
              >
                {message.text}
                {message.recommendations && (
                  <div className="mt-4 space-y-3">
                    {message.recommendations.map(({ restaurant, dishes }) => (
                      <section
                        key={restaurant.id}
                        className="overflow-hidden rounded-2xl border border-orange-100 bg-white text-ink shadow-sm"
                      >
                        <div className="flex items-start justify-between gap-3 bg-orange-50 px-4 py-3">
                          <div>
                            <h3 className="font-bold">{restaurant.name}</h3>
                            <p className="text-xs text-gray-600">{restaurant.cuisine} · {restaurant.city}</p>
                          </div>
                          <span className="shrink-0 rounded-full bg-white px-2.5 py-1 text-xs font-semibold">
                            ★ {restaurant.rating.toFixed(1)}
                          </span>
                        </div>
                        <ul className="divide-y divide-gray-100">
                          {dishes.map((dish) => (
                            <li key={dish.id} className="flex items-center justify-between gap-3 px-4 py-3">
                              <div className="min-w-0">
                                <p className="font-semibold">{dish.name}</p>
                                <p className="mt-1 text-xs text-gray-500">
                                  {dish.veg_type === "veg" ? "Vegetarian" : dish.veg_type}
                                  {dish.jain_friendly ? " · Jain-friendly" : ""}
                                  {` · Spice ${dish.spice_level}/5 · ★ ${dish.rating.toFixed(1)}`}
                                </p>
                                {dish.allergens.length > 0 && (
                                  <p className="mt-1 text-xs text-gray-500">
                                    Allergens: {dish.allergens.join(", ")}
                                  </p>
                                )}
                              </div>
                              <div className="shrink-0 text-right">
                                <p className="font-bold">₹{dish.price}</p>
                                {dish.eta_minutes && (
                                  <p className="mt-1 text-xs text-gray-500">{dish.eta_minutes} min</p>
                                )}
                              </div>
                            </li>
                          ))}
                        </ul>
                      </section>
                    ))}
                    <p className="text-xs text-gray-500">
                      Menu details are shown here; food photos aren’t included in the supplied dataset.
                    </p>
                  </div>
                )}
                {message.preview && (
                  <section className="mt-4 rounded-2xl border-2 border-brand/30 bg-orange-50 p-4 text-ink">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-xs font-bold uppercase tracking-wide text-brand">Order preview</p>
                        <h3 className="mt-1 font-bold">{message.preview.restaurant_name}</h3>
                      </div>
                      <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold">
                        ~{message.preview.eta_minutes} min
                      </span>
                    </div>
                    <ul className="my-3 space-y-2 border-y border-orange-200 py-3 text-sm">
                      {message.preview.items.map((item) => (
                        <li key={item.dish_id} className="flex justify-between gap-3">
                          <span>{item.quantity} × {item.name}</span>
                          <b>₹{item.subtotal}</b>
                        </li>
                      ))}
                    </ul>
                    <div className="flex justify-between text-sm">
                      <span>Subtotal</span><span>₹{message.preview.subtotal}</span>
                    </div>
                    <div className="mt-1 flex justify-between font-bold">
                      <span>Total</span><span>₹{message.preview.total}</span>
                    </div>
                    <p className="mt-3 text-xs text-gray-600">
                      Waiting for your confirmation. Nothing is ordered until you reply “yes”.
                    </p>
                  </section>
                )}
                {message.tools && message.tools.length > 0 && (
                  <ul className="mt-3 border-t border-black/10 pt-2 text-xs opacity-70 space-y-1">
                    {message.tools.map((tool, toolIndex) => (
                      <li key={`${tool.name}-${toolIndex}`}>{tool.name} · {tool.status}</li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
            {toolStatus && <p className="text-xs text-gray-500">{toolStatus}</p>}
          </div>
          <form onSubmit={sendMessage} className="p-4 border-t flex gap-3">
            <input
              className="flex-1 rounded-xl border px-4 py-3"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              placeholder="Ask Genie..."
            />
            <button
              className="rounded-xl bg-brand px-5 font-bold text-white disabled:opacity-50"
              disabled={loading}
            >
              Send
            </button>
          </form>
        </section>

        <aside className="rounded-3xl bg-white shadow-sm border border-black/5 p-5 h-fit">
          <h2 className="text-lg font-bold mb-4">Your cart</h2>
          {!cart?.items?.length ? (
            <p className="text-sm text-gray-500">Your cart is empty.</p>
          ) : (
            <div className="space-y-3">
              {cart.items.map((item: any) => (
                <div key={item.dish_id} className="flex justify-between gap-3 text-sm">
                  <span>{item.quantity} × {item.name}</span>
                  <b>₹{item.subtotal}</b>
                </div>
              ))}
              <div className="border-t pt-3 flex justify-between">
                <span>Total</span>
                <b>₹{cart.total}</b>
              </div>
              {cart.eta_minutes && (
                <p className="text-sm text-gray-500">Estimated arrival: {cart.eta_minutes} min</p>
              )}
            </div>
          )}
        </aside>
      </div>
    </main>
  );
}
