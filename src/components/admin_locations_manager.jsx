import { AdminItemsBooleanField } from "./admin_items_boolean_field";
import { AdminItemsManager } from "./admin_items_manager";
import { AdminItemsTextField } from "./admin_items_text_field";

export function AdminLocationsManager({ state }) {
  const { locations } = state;

  return (
    <AdminItemsManager
      itemType="location"
      columns={[
        "ID",
        "Name",
        "Zoom Link (optional)",
        "Online",
        "Who Sets the Call Link",
        "Visibility",
      ]}
      items={Object.values(locations)}
      note="New locations start out hidden, so you can finish setting them up (adding a Zoom link, marking them online) before students can choose them. Switch Visibility to Visible when a location is ready. At an online location, students give a video call link (or, if the location has a Zoom link, a breakout room); set it to TAs for helpers to use their own links from Online Setup."
    >
      {(item) => [
        item.id,
        <AdminItemsTextField
          itemType="location"
          placeholder="New Name"
          propType="name"
          item={item}
        />,
        <AdminItemsTextField
          itemType="location"
          placeholder="Zoom Link (optional)"
          propType="link"
          item={item}
        />,
        <AdminItemsBooleanField
          itemType="location"
          propType="online"
          label={`${item.name} online`}
          item={item}
        />,
        // Only online locations ask for a call link.
        item.online ? (
          <AdminItemsBooleanField
            itemType="location"
            propType="asks_call_link"
            label={`Who sets ${item.name}'s call link`}
            item={item}
            onText="Students"
            offText="TAs"
          />
        ) : (
          <>
            <span aria-hidden="true">—</span>
            <span className="visually-hidden">Not online</span>
          </>
        ),
        <AdminItemsBooleanField
          itemType="location"
          propType="visible"
          label={`${item.name} visibility`}
          item={item}
          onText="Visible"
          offText="Hidden"
        />,
      ]}
    </AdminItemsManager>
  );
}
