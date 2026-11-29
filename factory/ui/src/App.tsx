import { FrontList } from "./FrontList";
import { FrontView } from "./FrontView";
import { NewFront } from "./NewFront";
import { useRoute } from "./route";

export function App() {
  const route = useRoute();
  if (route.tela === "nova") return <NewFront />;
  if (route.tela === "frente") return <FrontView key={route.thread} id={route.thread} />;
  return <FrontList />;
}
