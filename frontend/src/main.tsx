import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router";
import AppSidebar from "@/components/AppSidebar";
import AppTopBar from "@/components/AppTopBar";
import SessionGate from "@/components/SessionGate";
import { createQueryClient } from "@/lib/queryClient";
import { applyTheme, initialTheme } from "@/lib/theme";
import ChangeDetail from "@/pages/ChangeDetail";
import ChangeList from "@/pages/ChangeList";
import Help from "@/pages/Help";
import JobList from "@/pages/JobList";
import ModelList from "@/pages/ModelList";
import Overview from "@/pages/Overview";
import ProposalDetail from "@/pages/ProposalDetail";
import ProposalList from "@/pages/ProposalList";
import "./index.css";

applyTheme(initialTheme());

const queryClient = createQueryClient();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <SessionGate>
        <div className="lg:flex">
          <AppSidebar />
          <div className="min-w-0 flex-1">
          <AppTopBar />
          <main className="mx-auto w-full max-w-[96rem] min-w-0 px-4 py-6 sm:px-6 lg:py-8">
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/changes" element={<ChangeList />} />
              <Route path="/changes/:id" element={<ChangeDetail />} />
              <Route path="/proposals" element={<ProposalList />} />
              <Route path="/proposals/:id" element={<ProposalDetail />} />
              <Route path="/jobs" element={<JobList />} />
              <Route path="/models" element={<ModelList />} />
              <Route path="/help" element={<Help />} />
            </Routes>
          </main>
          </div>
        </div>
        </SessionGate>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
